# Xuzhi

[中文说明](README.zh-CN.md)

Xuzhi is a local document workspace. Add your documents, organize them into libraries, and ask questions with citations to the original material. A new workspace starts empty. Create a local account on your first visit.

## Open the workspace

For the account service and empty workspace, use Python 3.12 or newer. From the repository root, create and activate a virtual environment, then run:

```sh
python -m pip install -r requirements.txt
python start.py
```

Open `http://127.0.0.1:8765/login?lang=en`. You can switch between English and Chinese from the sign-in page or the workspace header. Filenames, source passages, and generated answers are displayed as received.

## Work with documents

- **Documents** takes you to uploads. Pick a library, add files or folders, and start the upload. You can open **Parser settings** to select a parser.
- **Libraries** shows parsed documents and library indexes. The processing overview distinguishes parsing from indexing.
- **Ask your documents** lets you select sources and review a response alongside its citations.
- **History** shows uploads and previous conversations.

## Run the processing stack

Use Docker with Linux containers for PDF parsing, model-assisted answers, and graph indexing. From the repository root:

```sh
docker compose up -d --build
docker compose exec ollama ollama pull qwen3:8b
docker compose exec ollama ollama pull bge-m3
docker compose exec ollama ollama pull qwen2.5vl:7b
```

The [Chinese guide](README.zh-CN.md) covers model settings, parsers, storage, and stopping the containers. The local sign-in and workspace have been tested on Windows. The full processing stack still needs end-to-end validation.

## Repository layout

- [`xu-zhi-upload/`](xu-zhi-upload/) contains the local server, workers, and browser interface.
- [`rag_yupei/`](rag_yupei/) contains the adapted RAG-Anything code and its [license](rag_yupei/LICENSE).
- [`compose.yaml`](compose.yaml) defines the Docker services. [`.env.example`](.env.example) lists the configurable settings.

Local accounts share the workspace. Keep your `.env`, documents, and runtime databases on your own computer.
