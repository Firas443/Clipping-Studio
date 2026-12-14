param(
    [int]$Port = 7860
)

$projectDirectory = Split-Path -Parent $PSScriptRoot
$python = Join-Path $projectDirectory ".venv\Scripts\python.exe"
if (-not (Test-Path -LiteralPath $python)) {
    throw "Project environment was not found: $python"
}

Set-Location -LiteralPath $projectDirectory
& $python main.py web --host 127.0.0.1 --port $Port --no-browser
exit $LASTEXITCODE

