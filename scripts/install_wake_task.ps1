# Bir kez çalıştır: hafta içi 08:20'de bilgisayarı uykudan uyandıran görevi kurar
# ve uyandırma zamanlayıcılarını (prizde ve pilde) açar.
$script = Join-Path $PSScriptRoot "wake_for_scan.ps1"
$action = New-ScheduledTaskAction -Execute "powershell.exe" -Argument "-NoProfile -WindowStyle Hidden -ExecutionPolicy Bypass -File `"$script`""
$trigger = New-ScheduledTaskTrigger -Weekly -DaysOfWeek Monday,Tuesday,Wednesday,Thursday,Friday -At 08:20
$settings = New-ScheduledTaskSettingsSet -WakeToRun -AllowStartIfOnBatteries -DontStopIfGoingOnBatteries -StartWhenAvailable -ExecutionTimeLimit (New-TimeSpan -Hours 1)
Register-ScheduledTask -TaskName "IsArama-Uyandir" -Action $action -Trigger $trigger -Settings $settings `
    -Description "Günlük ilan taraması için bilgisayarı uykudan uyandırır ve Claude'u açar" -Force | Out-Null

# Uyandırma zamanlayıcıları: 1 = etkin (prizde ve pilde)
powercfg /setacvalueindex SCHEME_CURRENT SUB_SLEEP RTCWAKE 1
powercfg /setdcvalueindex SCHEME_CURRENT SUB_SLEEP RTCWAKE 1
powercfg /setactive SCHEME_CURRENT

Write-Host "Kuruldu: IsArama-Uyandir (hafta içi 08:20). Kaldırmak için: Unregister-ScheduledTask IsArama-Uyandir"
Read-Host "Kapatmak için Enter"
