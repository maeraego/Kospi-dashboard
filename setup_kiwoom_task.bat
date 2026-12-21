@echo off
rem Register KiwoomTrade_Daily: weekdays 09:05 / 15:15 / 15:45, hidden window, via run_hidden.vbs
rem StartWhenAvailable stays OFF on purpose: orders must not be sent at a random
rem late time (kiwoom_trader --auto also refuses outside its time windows).
rem Remove with: schtasks /Delete /TN KiwoomTrade_Daily /F
setlocal
set "HERE=%~dp0"
powershell -NoProfile -ExecutionPolicy Bypass -Command "$ErrorActionPreference='Stop'; $h=$env:HERE.TrimEnd('\'); $q=[char]34; $a=New-ScheduledTaskAction -Execute 'wscript.exe' -Argument ($q+$h+'\run_hidden.vbs'+$q+' kiwoom_trade.bat') -WorkingDirectory $h; $d=@('Monday','Tuesday','Wednesday','Thursday','Friday'); $t=@('09:05','15:15','15:45' | ForEach-Object { New-ScheduledTaskTrigger -Weekly -DaysOfWeek $d -At $_ }); $s=New-ScheduledTaskSettingsSet -AllowStartIfOnBatteries -DontStopIfGoingOnBatteries -MultipleInstances IgnoreNew -ExecutionTimeLimit (New-TimeSpan -Minutes 20); Register-ScheduledTask -TaskName 'KiwoomTrade_Daily' -Action $a -Trigger $t -Settings $s -Force | Out-Null"
if errorlevel 1 (
  echo FAILED to register KiwoomTrade_Daily
  exit /b 1
)
echo OK: KiwoomTrade_Daily registered, weekdays 09:05 15:15 15:45
exit /b 0
