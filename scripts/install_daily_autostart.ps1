param(
    [string]$TaskName = "AI Video Clipper Autonomous",
    [string]$StartTime = "07:30"
)

$starter = Join-Path $PSScriptRoot "start_autonomous.ps1"
if (-not (Test-Path -LiteralPath $starter)) {
    throw "Autonomous launcher was not found: $starter"
}

try {
    $at = [DateTime]::ParseExact($StartTime, "HH:mm", $null)
} catch {
    throw "StartTime must use 24-hour HH:mm format, for example 07:30."
}

$arguments = "-NoProfile -ExecutionPolicy Bypass -File `"$starter`""
$action = New-ScheduledTaskAction -Execute "powershell.exe" -Argument $arguments
$trigger = New-ScheduledTaskTrigger -Daily -At $at
$settings = New-ScheduledTaskSettingsSet `
    -StartWhenAvailable `
    -WakeToRun `
    -AllowStartIfOnBatteries `
    -DontStopIfGoingOnBatteries `
    -MultipleInstances IgnoreNew `
    -ExecutionTimeLimit ([TimeSpan]::Zero)

Register-ScheduledTask `
    -TaskName $TaskName `
    -Action $action `
    -Trigger $trigger `
    -Settings $settings `
    -Description "Starts AI Video Clipper each day so armed campaigns and publication queues can run." `
    -Force

Write-Host "Installed scheduled task '$TaskName' for $StartTime daily."
Write-Host "The task runs as the current Windows user and uses Windows Credential Manager."

