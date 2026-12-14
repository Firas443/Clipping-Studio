# Give this project to another Windows user

First, create a clean ZIP that excludes your accounts, private videos, generated uploads, models, and caches:

```powershell
powershell -ExecutionPolicy Bypass -File .\make_share_package.ps1
```

Give your friend the resulting `AI-Video-Clipper-<date>.zip`, not your working folder.

The new owner should extract the project into a normal writable folder, open PowerShell in that folder, and run:

```powershell
powershell -ExecutionPolicy Bypass -File .\setup_windows.ps1
```

They can alternatively double-click `setup_windows.bat`.

After setup, give them `TUTORIAL.txt` for the exact startup commands and the web-app and terminal account-connection steps.

The installer provides Python 3.12 when needed, creates `.venv`, installs everything in `requirements.txt`, downloads portable FFmpeg/FFprobe, installs Ollama from its official Windows installer, downloads `qwen3:4b`, creates the working folders, and verifies the important imports. The Ollama model is large, so initial setup can take time.

After installation, start the application with:

```powershell
.\start_web.bat
```

## Do not share personal runtime data

Do not manually ZIP the working project. The packaging script excludes these folders:

- `.venv`
- `.account-store`
- `.cache`
- `models`
- `output`
- `input`
- `campaigns`
- `temp`

These can contain large models, private videos, publication history, account identifiers, or generated media. OAuth tokens live in the original Windows Credential Manager and are not transferable. Your friend must create or use their own platform developer applications and connect their own YouTube, TikTok, or Instagram accounts.

For Python-only installation without Ollama automation, run:

```powershell
powershell -ExecutionPolicy Bypass -File .\setup_windows.ps1 -SkipOllama
```

To use a different local model:

```powershell
powershell -ExecutionPolicy Bypass -File .\setup_windows.ps1 -OllamaModel "qwen3:1.7b"
```
