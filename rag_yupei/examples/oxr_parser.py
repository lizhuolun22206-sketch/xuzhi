"""OXR parser adapter for RAG-Anything.

OXR (SoMark's open-source document parser, 1.3B) — exposed here as a
bring-your-own-parser (BYOP) so RAG-Anything can consume its output
directly. Instead of running MinerU/PaddleOCR on shared local GPUs, this
adapter calls OXR's free REST API (https://free-oxr.somark.cn/api/v1),
downloads any extracted images to the local output directory, and returns
the same flat content-block schema that every built-in parser yields.

Register and use:
    from raganything.parser import register_parser
    from examples.oxr_parser import OXRAPIParser
    register_parser("oxr", OXRAPIParser)

    RAGAnythingConfig(parser="oxr")
    # or from CLI:
    #   python examples/parse_query_split_example.py parse doc.pdf --parser oxr
"""

from __future__ import annotations

import json
import logging
import re
import urllib.error
import urllib.parse
import urllib.request
from pathlib import Path
from typing import Any, Dict, List, Optional, Union

from raganything.parser import Parser

logger = logging.getLogger(__name__)

# Free OXR API base. Override via the OXR_API_BASE env var.
_DEFAULT_BASE_URL = "https://free-oxr.somark.cn/api/v1"
_API_KEY = "dummy"  # Free tier accepts any value

# OXR JSON -> RAG-Anything block type mapping.
# Values map onto the exact same shapes _text_to_content_blocks / MinerU
# produce, so downstream (separate_content, vdb, graph) is unchanged.
_TEXT_TYPES = {"Text", "title", "Title", "paragraph", "List", "Ref", "Footnote"}
_IMAGE_TYPES = {"Picture", "Image", "Chart", "Signature", "Stamp", "Icon"}
_TABLE_TYPES = {"Table"}
_CODE_TYPES = {"Code"}
_MATH_TYPES = {"Math", "Formula", "Equation"}


def _extract_image_url(content: str) -> Optional[str]:
    """Extract the ![alt](url) URL out of a Picture block's markdown content."""
    if not content:
        return None
    match = re.search(r"!\[[^\]]*\]\(([^)\s]+)", content)
    return match.group(1) if match else None


def _guess_ext(url: str, content_type: str) -> str:
    path_suffix = Path(urllib.parse.urlparse(url).path).suffix.lower()
    if path_suffix in {".png", ".jpg", ".jpeg", ".webp", ".gif", ".bmp"}:
        return path_suffix
    ct = (content_type or "").split(";")[0].strip().lower()
    mapping = {"image/png": ".png", "image/jpeg": ".jpg", "image/webp": ".webp",
               "image/gif": ".gif", "image/bmp": ".bmp"}
    return mapping.get(ct, ".png")


class OXRAPIParser(Parser):
    """Parse PDFs by calling the OXR free REST API (no local GPU needed).

    The OXR service does the actual layout analysis + recognition remotely
    and returns structured JSON/Markdown. We fetch its JSON, download any
    image blocks to the local output directory (so the vision pipeline can
    read them as local files), and emit the flat content-block list that the
    rest of RAG-Anything expects.
    """

    def __init__(self, base_url: Optional[str] = None, timeout: int = 300):
        super().__init__()
        import os
        self.base_url = (base_url or os.getenv("OXR_API_BASE") or _DEFAULT_BASE_URL).rstrip("/")
        self.timeout = timeout

    def check_installation(self) -> bool:
        return True  # only needs outbound HTTPS; enforced in check_installation()

    def _http_post_form(self, endpoint: str, fields: Dict[str, str],
                        file_field: str, file_path: Path) -> bytes:
        import os
        if os.getenv("XUZHI_ALLOW_CLOUD_PARSING") != "1":
            raise RuntimeError("云端解析默认关闭；启用前请确认资料允许发送到外部服务，并设置 XUZHI_ALLOW_CLOUD_PARSING=1")
        boundary = "----oxraganything" + str(Path(file_path).stat().st_mtime_ns)
        body = b""
        for key, value in fields.items():
            body += (
                f'--{boundary}\r\n'
                f'Content-Disposition: form-data; name="{key}"\r\n\r\n'
                f'{value}\r\n'
            ).encode("utf-8")
        body += (
            f'--{boundary}\r\n'
            f'Content-Disposition: form-data; name="{file_field}"; '
            f'filename="{file_path.name}"\r\n'
            f'Content-Type: application/octet-stream\r\n\r\n'
        ).encode("utf-8")
        with open(file_path, "rb") as fh:
            body += fh.read()
        body += f"\r\n--{boundary}--\r\n".encode("utf-8")

        req = urllib.request.Request(
            f"{self.base_url}{endpoint}",
            data=body,
            headers={
                "Content-Type": f"multipart/form-data; boundary={boundary}",
                "User-Agent": "RAG-Anything/OXR-adapter",
            },
            method="POST",
        )
        with urllib.request.urlopen(req, timeout=self.timeout) as resp:
            return resp.read()

    def _download_to(self, url: str, out_dir: Path) -> Path:
        suffix = _guess_ext(url, "")
        out_path = out_dir / f"oxr_img_{len(list(out_dir.glob('oxr_img_*')))}{suffix}"
        req = urllib.request.Request(url, headers={"User-Agent": "RAG-Anything/OXR-adapter"})
        with urllib.request.urlopen(req, timeout=60) as resp:
            out_path.write_bytes(resp.read())
        return out_path

    # ── main entry: convert OXR JSON pages -> flat content blocks ──────────
    def _convert(self, oxr_json: Dict[str, Any], out_dir: Path) -> List[Dict[str, Any]]:
        blocks: List[Dict[str, Any]] = []
        for page in oxr_json.get("pages", []):
            page_idx = int(page.get("page_num", 0))
            for blk in page.get("blocks", []):
                otype = (blk.get("type") or "").strip()
                content = blk.get("content", "") or ""
                bbox = blk.get("bbox")

                if otype in _TEXT_TYPES:
                    text = content.strip()
                    if not text:
                        continue
                    item: Dict[str, Any] = {"type": "text", "text": text, "page_idx": page_idx}
                    if otype in ("Title", "title"):
                        item["text_level"] = 1
                    blocks.append(item)

                elif otype in _IMAGE_TYPES:
                    url = _extract_image_url(content)
                    if not url:
                        # Fallback: treat content as literal text if it's not an image ref
                        if content.strip():
                            blocks.append({"type": "text", "text": content.strip(), "page_idx": page_idx})
                        continue
                    try:
                        local = self._download_to(url, out_dir)
                    except Exception as exc:
                        logger.warning("OXR: failed to download image %s (%s); keeping as text", url, exc)
                        blocks.append({"type": "text", "text": content.strip(), "page_idx": page_idx})
                        continue
                    blocks.append({
                        "type": "image",
                        "img_path": str(local),
                        "img_caption": [],
                        "img_footnote": [],
                        "page_idx": page_idx,
                    })

                elif otype in _TABLE_TYPES:
                    text = content.strip()
                    # OXR table block: content may already be markdown text; keep it
                    item = {"type": "table", "page_idx": page_idx}
                    if text:
                        item["table_body"] = text
                    blocks.append(item)

                elif otype in _MATH_TYPES:
                    text = content.strip()
                    if text:
                        blocks.append({"type": "equation", "text": text, "page_idx": page_idx})

                else:
                    # Unknown type: try to salvage any text
                    text = content.strip()
                    if text:
                        blocks.append({"type": "text", "text": text, "page_idx": page_idx})
        return blocks

    # Free tier limits: 20 pages / 10 MB per file. We split below 20 so the
    # size also stays under the cap (splitting by pages shrinks both).
    SPLIT_TARGET = 18

    @staticmethod
    def _count_pages(pdf_path: Path) -> int:
        try:
            from pypdf import PdfReader
            with PdfReader(str(pdf_path)) as reader:
                return len(reader.pages)
        except Exception as exc:
            logger.warning("OXR: could not count pages (%s)", exc)
            return 0

    def _split_pdf_pages(self, pdf_path: Path, start: int, end: int,
                         cache_dir: Path) -> Path:
        """Write pages [start, end) of pdf_path to a temp file in cache_dir."""
        from pypdf import PdfReader, PdfWriter
        import os
        out_path = cache_dir / f"{pdf_path.stem}_{start:03d}_{end:03d}.pdf"
        reader = PdfReader(str(pdf_path))
        expected = min(end, len(reader.pages)) - start
        if out_path.exists():
            try:
                if len(PdfReader(str(out_path)).pages) == expected:
                    return out_path
            except Exception:
                pass
        temp = out_path.with_name(out_path.stem + f".{os.getpid()}.tmp.pdf")
        try:
            writer = PdfWriter()
            for i in range(start, min(end, len(reader.pages))):
                writer.add_page(reader.pages[i])
            writer.write(str(temp))
        except (TypeError, ValueError, AttributeError) as exc:
            logger.warning("OXR: PDF links incompatible with pypdf; preserving page content via fallback: %s", exc)
            import copy
            from pypdf.generic import NameObject, ArrayObject
            writer = PdfWriter()
            for i in range(start, min(end, len(reader.pages))):
                page = copy.copy(reader.pages[i])
                annotations = page.get('/Annots')
                if annotations:
                    annotations = annotations.get_object()
                    page[NameObject('/Annots')] = ArrayObject([ref for ref in annotations if ref.get_object().get('/Subtype') != '/Link'])
                writer.add_page(page)
            writer.write(str(temp))
        if len(PdfReader(str(temp)).pages) != expected:
            raise ValueError("PDF split page count mismatch")
        temp.replace(out_path)
        return out_path

    def _parse_chunk(self, chunk_pdf: Path, out_dir: Path) -> List[Dict[str, Any]]:
        logger.info("OXR: calling free API for %s", chunk_pdf.name)
        raw = self._http_post_form(
            "/parse/sync",
            fields={"api_key": _API_KEY, "output_formats": "json"},
            file_field="file",
            file_path=chunk_pdf,
        )
        payload = json.loads(raw.decode("utf-8"))
        result = payload.get("data", {}).get("result", {})
        if result.get("error"):
            raise RuntimeError(f"OXR API error: {result['error']}")
        oxr_json = result.get("outputs", {}).get("json")
        if not oxr_json:
            raise RuntimeError("OXR API returned empty 'outputs.json'")
        return self._convert(oxr_json, out_dir)

    # ── base-class methods RAG-Anything calls ──────────────────────────────
    def parse_pdf(self, pdf_path, output_dir: Optional[str] = None,
                  method: str = "auto", **kwargs) -> List[Dict[str, Any]]:
        pdf_path = Path(pdf_path)
        if not pdf_path.exists():
            raise FileNotFoundError(f"PDF file does not exist: {pdf_path}")
        out_dir = Path(output_dir) if output_dir else pdf_path.parent / "oxr_output"
        out_dir.mkdir(parents=True, exist_ok=True)

        page_count = self._count_pages(pdf_path)
        size_mb = pdf_path.stat().st_size / (1024 * 1024)
        logger.info("OXR: %s | %d pages | %.1f MB", pdf_path.name, page_count, size_mb)

        if page_count <= self.SPLIT_TARGET:
            blocks = self._parse_chunk(pdf_path, out_dir)
        else:
            logger.info("OXR: %d pages > %d — auto-splitting into <20-page chunks",
                        page_count, self.SPLIT_TARGET)
            blocks: List[Dict[str, Any]] = []
            for start in range(0, page_count, self.SPLIT_TARGET):
                end = min(start + self.SPLIT_TARGET, page_count)
                sub = self._split_pdf_pages(pdf_path, start, end, out_dir)
                logger.info("OXR: chunk pages %d-%d -> %s", start, end, sub.name)
                chunk_blocks = self._parse_chunk(sub, out_dir)
                # Re-base page_idx so blocks map to the ORIGINAL page numbers.
                for b in chunk_blocks:
                    b["page_idx"] = b.get("page_idx", 0) + start
                blocks.extend(chunk_blocks)

        logger.info("OXR: parsed %s -> %d content blocks", pdf_path.name, len(blocks))
        return blocks

    def parse_image(self, image_path, output_dir: Optional[str] = None,
                    **kwargs) -> List[Dict[str, Any]]:
        raise NotImplementedError("OXR parser: use parse_pdf for image files")

    def parse_document(self, file_path, method: str = "auto",
                       output_dir: Optional[str] = None, **kwargs) -> List[Dict[str, Any]]:
        file_path = Path(file_path)
        if file_path.suffix.lower() != ".pdf":
            raise NotImplementedError("OXR parser adapter currently supports PDF only")
        return self.parse_pdf(file_path, output_dir=output_dir, method=method, **kwargs)
