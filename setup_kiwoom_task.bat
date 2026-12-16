@echo off
rem Register KiwoomTrade_Daily: weekdays 15:45, hidden window, via run_hidden.vbs
rem StartWhenAvailable stays OFF on purpose: after-hours close orders are only
rem accepted 15:40-16:00, so a late catch-up run must not happen.
rem Remove with: schtasks /Delete /TN KiwoomTrade_Daily /F
setlocal
set "HERE=%~dp0"
powershell -NoProfile -ExecutionPolicy Bypass -Command "$ErrorActionPreference='Stop'; $h=$env:HERE.TrimEnd('\'); $q=[char]34; $a=New-ScheduledTaskAction -Execute 'wscript.exe' -Argument ($q+$h+'\run_hidden.vbs'+$q+' kiwoom_trade.bat') -WorkingDirectory $h; $t=New-ScheduledTaskTrigger -Weekly -DaysOfWeek Monday,Tuesday,Wednesday,Thursday,Friday -At '15:45'; $s=New-ScheduledTaskSettingsSet -AllowStartIfOnBatteries -DontStopIfGoingOnBatteries -MultipleInstances IgnoreNew -ExecutionTimeLimit (New-TimeSpan -Minutes 12); Register-ScheduledTask -TaskName 'KiwoomTrade_Daily' -Action $a -Trigger $t -Settings $s -Force | Out-Null"
if errorlevel 1 (
  echo FAILED to register KiwoomTrade_Daily
  exit /b 1
)
echo OK: KiwoomTrade_Daily registered, weekdays 15:45
exit /b 0
