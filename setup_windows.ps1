param(
    [string]$OllamaModel = "qwen3:4b",
    [switch]$SkipOllama,
    [switch]$SkipModelDownload
)

$ErrorActionPreference = "Stop"
Set-StrictMode -Version Latest

$ProjectDirectory = Split-Path -Parent $MyInvocation.MyCommand.Path
Set-Location -LiteralPath $ProjectDirectory

function Write-Step([string]$Message) {
    Write-Host "`n==> $Message" -ForegroundColor Cyan
}

function Find-Python312 {
    $Launcher = Get-Command py -ErrorAction SilentlyContinue
    if ($Launcher) {
        try {
            $Resolved = (& py -3.12 -c "import sys; print(sys.executable)" 2>$null).Trim()
            if ($LASTEXITCODE -eq 0 -and $Resolved -and (Test-Path -LiteralPath $Resolved)) {
                return $Resolved
            }
        } catch {}
    }
    $Candidates = @(
        (Join-Path $env:LOCALAPPDATA "Programs\Python\Python312\python.exe"),
        "C:\Python312\python.exe"
    )
    foreach ($Candidate in $Candidates) {
        if (Test-Path -LiteralPath $Candidate) { return $Candidate }
    }
    return $null
}

Write-Step "Checking Python 3.12"
$Python = Find-Python312
if (-not $Python) {
    Write-Host "Python 3.12 is missing. Downloading the official 64-bit Python 3.12.10 installer..."
    $PythonInstaller = Join-Path ([IO.Path]::GetTempPath()) "python-3.12.10-amd64.exe"
    Invoke-WebRequest `
        -Uri "https://www.python.org/ftp/python/3.12.10/python-3.12.10-amd64.exe" `
        -OutFile $PythonInstaller
    $Process = Start-Process `
        -FilePath $PythonInstaller `
        -ArgumentList "/quiet InstallAllUsers=0 PrependPath=1 Include_test=0" `
        -Wait `
        -PassThru
    if ($Process.ExitCode -ne 0) {
        throw "Python installation failed with exit code $($Process.ExitCode)."
    }
    $Python = Find-Python312
    if (-not $Python) { throw "Python 3.12 installed but could not be located. Restart Windows and run this script again." }
}
Write-Host "Using: $Python"

Write-Step "Creating the project virtual environment"
if (-not (Test-Path -LiteralPath ".venv\Scripts\python.exe")) {
    & $Python -m venv .venv
    if ($LASTEXITCODE -ne 0) { throw "Could not create .venv." }
}
$VenvPython = Join-Path $ProjectDirectory ".venv\Scripts\python.exe"

Write-Step "Installing Python dependencies"
& $VenvPython -m pip install --upgrade pip setuptools wheel
if ($LASTEXITCODE -ne 0) { throw "Could not update pip." }
& $VenvPython -m pip install -r requirements.txt
if ($LASTEXITCODE -ne 0) { throw "Project dependency installation failed." }

Write-Step "Downloading or locating portable FFmpeg and FFprobe"
& $VenvPython -c "import shutil, static_ffmpeg; static_ffmpeg.add_paths(weak=True); assert shutil.which('ffmpeg') and shutil.which('ffprobe'); print('FFmpeg:', shutil.which('ffmpeg')); print('FFprobe:', shutil.which('ffprobe'))"
if ($LASTEXITCODE -ne 0) { throw "FFmpeg setup failed." }

if (-not $SkipOllama) {
    Write-Step "Checking Ollama"
    $OllamaCommand = Get-Command ollama -ErrorAction SilentlyContinue
    $OllamaPath = if ($OllamaCommand) { $OllamaCommand.Source } else { $null }
    if (-not $OllamaPath) {
        $KnownOllama = Join-Path $env:LOCALAPPDATA "Programs\Ollama\ollama.exe"
        if (Test-Path -LiteralPath $KnownOllama) { $OllamaPath = $KnownOllama }
    }
    if (-not $OllamaPath) {
        Write-Host "Installing Ollama with the official Windows installer script..."
        $OfficialInstaller = Invoke-RestMethod -Uri "https://ollama.com/install.ps1"
        Invoke-Expression $OfficialInstaller
        $KnownOllama = Join-Path $env:LOCALAPPDATA "Programs\Ollama\ollama.exe"
        $OllamaCommand = Get-Command ollama -ErrorAction SilentlyContinue
        $OllamaPath = if ($OllamaCommand) { $OllamaCommand.Source } elseif (Test-Path -LiteralPath $KnownOllama) { $KnownOllama } else { $null }
    }
    if (-not $OllamaPath) { throw "Ollama installation finished but ollama.exe could not be located." }

    try {
        Invoke-RestMethod -Uri "http://127.0.0.1:11434/api/version" -TimeoutSec 2 | Out-Null
    } catch {
        Start-Process -FilePath $OllamaPath -ArgumentList "serve" -WindowStyle Hidden
        $Ready = $false
        for ($Attempt = 0; $Attempt -lt 20; $Attempt++) {
            Start-Sleep -Milliseconds 500
            try {
                Invoke-RestMethod -Uri "http://127.0.0.1:11434/api/version" -TimeoutSec 2 | Out-Null
                $Ready = $true
                break
            } catch {}
        }
        if (-not $Ready) { throw "Ollama did not start. Open Ollama once, then rerun this script." }
    }

    if (-not $SkipModelDownload) {
        Write-Step "Downloading the local AI model $OllamaModel"
        & $OllamaPath pull $OllamaModel
        if ($LASTEXITCODE -ne 0) { throw "Ollama model download failed." }
    }
}

Write-Step "Preparing folders and verifying the installation"
New-Item -ItemType Directory -Force -Path "campaigns\inbox", "input", "output" | Out-Null
& $VenvPython -c "import ai_video_clipper, faster_whisper, gradio, torch; print('Python application imports: OK')"
if ($LASTEXITCODE -ne 0) { throw "The final Python import check failed." }

Write-Host "`nSetup complete." -ForegroundColor Green
Write-Host "Start the app with:"
Write-Host "  .\start_web.bat" -ForegroundColor Yellow
Write-Host "or:"
Write-Host "  .\.venv\Scripts\python.exe main.py web" -ForegroundColor Yellow
Write-Host "`nSocial publishing accounts and developer credentials must be connected separately by the new owner."
