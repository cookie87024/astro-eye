# Astro eye - run autonomous mode and the review page in the background on Windows,
# started automatically when you log on (the Windows equivalent of the systemd services).
# Run once from the repo folder:  powershell -ExecutionPolicy Bypass -File deploy\windows\register-tasks.ps1
# Remove again:                   Unregister-ScheduledTask -TaskName "AstroEye*" -Confirm:$false
$repo = (Resolve-Path "$PSScriptRoot\..\..").Path
$py = Join-Path $env:USERPROFILE "astroeye-venv\Scripts\pythonw.exe"   # pythonw = no console window
$results = Join-Path $repo "results"
$settings = New-ScheduledTaskSettingsSet -AllowStartIfOnBatteries -DontStopIfGoingOnBatteries `
            -RestartCount 999 -RestartInterval (New-TimeSpan -Minutes 1) -ExecutionTimeLimit 0 `
            -Priority 7
$trigger = New-ScheduledTaskTrigger -AtLogOn -User $env:USERNAME

$auto = New-ScheduledTaskAction -Execute $py -WorkingDirectory $repo `
        -Argument "-m astroeye auto `"$results`" --check-days 1"
Register-ScheduledTask -TaskName "AstroEye auto" -Action $auto -Trigger $trigger -Settings $settings -Force | Out-Null

$review = New-ScheduledTaskAction -Execute $py -WorkingDirectory $repo `
          -Argument "-m astroeye review `"$results`" --host 127.0.0.1"
Register-ScheduledTask -TaskName "AstroEye review" -Action $review -Trigger $trigger -Settings $settings -Force | Out-Null

Start-ScheduledTask -TaskName "AstroEye auto"
Start-ScheduledTask -TaskName "AstroEye review"
Write-Host "Running. Review page: http://localhost:8765   Queue: python -m astroeye auto results --show"
