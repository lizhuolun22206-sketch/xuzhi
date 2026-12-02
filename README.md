# 序知：本地多模态知识工作台

[English README](README.en.md)

上传自己的资料，查看解析结果，按知识库组织图谱与向量，并根据文档进行带引用的问答。

这个仓库只包含程序代码、界面素材和部署配置。首次运行没有文档、论文、解析结果、图谱、向量、问答历史或预设账号。网页、数据和模型服务在使用者自己的电脑运行，不依赖原开发服务器。

## 本地运行

完整解析与建图建议使用 Docker Desktop 的 Linux 容器，或在本地 Linux / WSL2 中运行。部分解析与进程锁使用 Linux 接口，Windows 原生 Python 仅验证过登录、空工作区和查询接口，不能据此认为完整解析链路已经通过测试。

安装 Docker Desktop 后，在本目录运行：

```sh
docker compose up -d --build
docker compose exec ollama ollama pull qwen3:8b
docker compose exec ollama ollama pull bge-m3
docker compose exec ollama ollama pull qwen2.5vl:7b
```

打开 http://127.0.0.1:8765 ，自行注册本地账号。账号仅在这套本地工作区中使用，没有默认密码。

首次构建需要下载 Python 依赖；首次解析也可能下载识别模型。模型权重没有放进源码包。默认 Compose 可使用 CPU，较大的 PDF、视觉模型与建图任务需要足够的内存和计算资源；没有承诺普通电脑能达到服务器处理速度。选择其他模型时请修改 `.env` 中的 `LLM_MODEL` / `VISION_MODEL` 并自行下载，回答质量随模型变化。

默认启用本地 MinerU 通道。PaddleOCR-VL 属于可选依赖，需要另行安装 PaddleOCR 与对应运行时，并在本机启动 `paddle_daemon.py`。本仓库不会连接原有解析服务。OXR 云端解析默认关闭；只有明确允许外发资料时才启用 `XUZHI_ALLOW_CLOUD_PARSING=1`，这会把资料发送给外部解析服务。

停止本机服务：

```sh
docker compose down
```

数据保存在使用者本机 Docker 的 workspace 卷中。停止服务会保留资料；需要清空自己导入的数据时，先确认备份和卷的用途，再通过 Docker 管理界面删除本项目的 workspace 卷。

## 仅启动网页与账户服务

使用 Python 3.12 或更新的兼容版本：

```sh
python -m venv .venv
# Windows: .venv\Scripts\activate
# Linux / macOS: source .venv/bin/activate
pip install -r requirements.txt
python start.py
```

该方式可以管理空工作区、注册登录和查看页面。完整文档处理还需要 `pip install ./rag_yupei`、本地模型服务及操作系统依赖；不要把页面能打开误认为模型、解析和建图已经全部配置完成。

## 数据与隐私

- Git 仓库不包含任何真实文献、业务数据、已有账号、日志、截图、录屏或模型权重。
- 程序运行后生成的数据库、文档目录、图谱、向量和配置密钥已加入忽略规则。
- `.env.example` 是无密钥模板，自己的 `.env` 不应提交。
- 默认只把网页端口绑定到本机回环地址，供本人使用；本地账号共用一个工作区，不提供多租户隔离。
- 下载依赖与模型需要联网；这与将用户文档发送给云端解析是两件事。

## 验证范围

已在临时空目录验证：Python 源码语法、注册、登录、首页返回、文档目录为空、问答历史为空。测试数据仅存在于临时目录。

当前电脑没有 Docker 引擎，尚未完成容器构建及本地模型、PDF 解析、建图、问答的全链路验收。部署文件是本地部署方案，不能当成已验证的一键离线镜像。

## 第三方代码

`rag_yupei` 基于 RAG-Anything，保留其原有许可；KaTeX 与 marked 的许可保留在素材目录中。模型使用各自的许可。当前未为本项目新增统一开源许可。

部署参考：[Docker Compose 文档](https://docs.docker.com/compose/gettingstarted/)、[Ollama Docker 文档](https://docs.ollama.com/docker)、[Qwen3 模型页](https://ollama.com/library/qwen3:8b)。
