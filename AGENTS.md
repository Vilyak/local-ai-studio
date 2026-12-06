# AGENTS.md

## Project

Local AI Studio: a local Windows desktop app (Streamlit + SQLite) that imports
ChatGPT-prepared project JSON, manages clips, and later renders them through
ComfyUI and assembles them with FFmpeg.

## Hard rules

- Do not modify the user's ComfyUI installation or its Python environment.
- Never invent ComfyUI node IDs or workflow input names.
- No OpenAI API integration, no API keys, no cloud services.
- Bind the UI to 127.0.0.1.
- SQLite is the source of truth; never rely on Streamlit session state for
  persisted data.
- Never mark a clip completed without verifying its output file.
- Never delete user files or ComfyUI model files.
- Do not overwrite completed clips or workflow templates.
- Only one ComfyUI generation may be active at a time.
- Do not execute code or shell commands from imported JSON.

## Environment

- Windows, PowerShell 5.1, Python 3.12 in `.venv`.
- Install: `py -3.12 -m venv .venv` then
  `.\.venv\Scripts\python -m pip install -r requirements.txt`.
- Run app: `.\.venv\Scripts\python -m streamlit run app.py`
- Tests: `.\.venv\Scripts\python -m pytest`
- Lint: `.\.venv\Scripts\python -m ruff check .`

Run tests and lint after every meaningful change. Update README.md at the end
of each phase.
