# Xuzhi

[中文说明](README.md)

Xuzhi is a local document workspace. Add your documents, organize them into libraries, and ask questions with references to the original material.

## Open the workspace

For the account service and empty workspace, use Python 3.12 or newer. From the repository root, create and activate a virtual environment, then run:

```sh
python -m pip install -r requirements.txt
python start.py
```

Open `http://127.0.0.1:8765/login?lang=en` and create a local account. You can switch between English and Chinese from the sign-in page or the workspace header. Filenames, source passages, and generated answers are displayed as received.

## Work with documents

- **Documents** takes you to uploads. Pick a library, add files or folders, and start the upload. You can open **Parser settings** to select a parser.
- **Libraries** shows parsed documents and library indexes. The processing overview distinguishes parsing from indexing.
- **Ask your documents** lets you select sources and review a response alongside its citations.
- **History** shows uploads and previous conversations.

For local models, PDF parsing, and graph construction, use the Docker or Linux/WSL2 setup in the [project documentation](README.md). The repository starts with an empty workspace and no preset accounts. Local accounts share this workspace.
