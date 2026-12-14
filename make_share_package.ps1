param(
    [string]$Destination
)

$ErrorActionPreference = "Stop"
$ProjectDirectory = Split-Path -Parent $MyInvocation.MyCommand.Path
$Stamp = Get-Date -Format "yyyyMMdd-HHmmss"
if (-not $Destination) {
    $Destination = Join-Path (Split-Path -Parent $ProjectDirectory) "AI-Video-Clipper-$Stamp.zip"
}
$Destination = [IO.Path]::GetFullPath($Destination)
if (Test-Path -LiteralPath $Destination) {
    throw "Destination already exists: $Destination"
}

$StagingRoot = Join-Path ([IO.Path]::GetTempPath()) ("ai-video-clipper-share-" + [guid]::NewGuid())
$StagingProject = Join-Path $StagingRoot "AI Video Clipper"
New-Item -ItemType Directory -Path $StagingProject | Out-Null
$Excluded = @(
    ".git", ".venv", ".account-store", ".cache", ".pytest_cache",
    "models", "output", "input", "temp", "campaigns", "__pycache__",
    ".coverage", ".env"
)

try {
    Get-ChildItem -LiteralPath $ProjectDirectory -Force | Where-Object {
        $_.Name -notin $Excluded -and $_.FullName -ne $Destination
    } | ForEach-Object {
        Copy-Item -LiteralPath $_.FullName -Destination $StagingProject -Recurse -Force
    }
    Compress-Archive -Path (Join-Path $StagingProject "*") -DestinationPath $Destination -CompressionLevel Optimal
} finally {
    if (Test-Path -LiteralPath $StagingRoot) {
        Remove-Item -LiteralPath $StagingRoot -Recurse -Force
    }
}

Write-Host "Clean share package created:" -ForegroundColor Green
Write-Host $Destination
Write-Host "Private videos, account data, generated output, models, and caches were excluded."
