# Windows Görev Zamanlayıcı bilgisayarı uykudan uyandırıp bunu çalıştırır.
# Claude uygulamasını açar ve bilgisayarı bir süre uyanık tutar; zamanlanmış
# tarama başlayınca uygulamanın kendi "çalışırken uyanık tut" ayarı devralır.
param([int]$Minutes = 45)

$PSDefaultParameterValues['Add-Content:Encoding'] = 'utf8'
$log = Join-Path $PSScriptRoot "..\outputs\wake.log"
Add-Content $log "$(Get-Date -Format s) uyandı"

Add-Type @"
using System;
using System.Runtime.InteropServices;
public static class Power {
    [DllImport("kernel32.dll")] public static extern uint SetThreadExecutionState(uint flags);
}
"@
# Sistem + ekran gerekli: bu cihaz Modern Standby kullanıyor, ekran açılmadan ağ bağlanmıyor
$ES_CONTINUOUS = [uint32]"0x80000000"; $ES_SYSTEM = [uint32]1; $ES_DISPLAY = [uint32]2
[Power]::SetThreadExecutionState($ES_CONTINUOUS -bor $ES_SYSTEM -bor $ES_DISPLAY) | Out-Null

if (-not (Get-Process -Name Claude -ErrorAction SilentlyContinue | Where-Object Path -like "*WindowsApps*")) {
    Start-Process "shell:AppsFolder\Claude_pzs8sxrjxfjjc!Claude"
    Add-Content $log "$(Get-Date -Format s) Claude uygulaması başlatıldı"
}

Start-Sleep -Seconds ($Minutes * 60)
[Power]::SetThreadExecutionState($ES_CONTINUOUS) | Out-Null
Add-Content $log "$(Get-Date -Format s) uyanık tutma bitti"
