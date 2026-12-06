# Packaging

Local AI Studio is distributed as a portable Windows release folder or zip. The
package contains the app source and an installer script; it does not include a
Python environment, user projects, logs, ComfyUI, or model files.

## Build a release

Prerequisites:

- the project virtual environment exists (`.venv`);
- tests and lint pass;
- FFmpeg is available on `PATH` if you want to test assembly.

From the repository root:

```powershell
powershell -NoProfile -ExecutionPolicy Bypass -File .\scripts\package.ps1 -Version 0.1.0
```

The script runs `pytest` and `ruff` first. Use `-SkipChecks` only for a quick
local package:

```powershell
powershell -NoProfile -ExecutionPolicy Bypass -File .\scripts\package.ps1 -Version 0.1.0 -SkipChecks
```

Outputs:

```text
dist/
├── local-ai-studio-0.1.0/       # portable release folder
└── local-ai-studio-0.1.0.zip    # zip for distribution
```

## Package contents

- `app.py`, `src/`, `.streamlit/`
- `config/settings.yaml` generated from `config/settings.example.yaml`
- `examples/`, `schemas/`, `docs/`
- `requirements.txt`, `README.md`, `VERSION`
- `install.bat`, `install.ps1`, `start.bat`

Excluded: `.venv`, `data/`, `logs/`, caches, `.streamlit/secrets.toml`, local
workflow files, and the developer packaging script. Existing
`config/workflow_api.json` and `config/workflow_mapping.json` are never included.

## Install

1. Extract the zip to a writable folder, for example
   `C:\Users\<you>\Apps\local-ai-studio`.
2. Double-click `install.bat`.
3. Wait for the virtual environment and dependencies to install.
4. Double-click `start.bat`.

The app opens at `http://127.0.0.1:8501`. No administrator rights are required.

## Upgrade

1. Back up `data/` and `config/` from the old folder.
2. Extract the new release into a new folder.
3. Run `install.bat` in the new folder.
4. Copy your `data/` folder and any custom `config/workflow_api.json` or
   `config/workflow_mapping.json` into the new folder.
5. Start the app and verify the projects, clips, and settings.

Do not copy the old `.venv`; recreate it with `install.bat`.

## Distribution notes

- The package is unsigned. Windows SmartScreen may show a warning; use
  **More info → Run anyway** only for a package you built or trust.
- Code signing can be added to the zip/folder outside this repository.
- The installer only creates a Python virtual environment and installs
  `requirements.txt`. It does not change ComfyUI, its Python environment, or
  model files.
- Network access is required during installation to download Python packages.
- FFmpeg/ffprobe are external dependencies for the Assembly page. Install them
  separately and ensure they are on `PATH`, or set absolute paths in Settings.

## Manual check

1. Build a package with the command above.
2. Extract the zip to a clean folder.
3. Run `install.bat`; confirm `.venv` and `config/settings.yaml` are created.
4. Run `start.bat`; confirm the app opens on `127.0.0.1:8501`.
5. Import a sample project, restart the app, and confirm the project persists.
6. Confirm no `data/` or `logs/` from the build machine is present in the zip.
