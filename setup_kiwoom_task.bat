@echo off
rem Register weekday 15:45 task for kiwoom_trade.bat (hidden window via run_hidden.vbs)
cd /d "%~dp0"
schtasks /Create /F /TN "KiwoomMomentum" /SC WEEKLY /D MON,TUE,WED,THU,FRI /ST 15:45 /TR "wscript.exe \"%~dp0run_hidden.vbs\" kiwoom_trade.bat"
echo Done. Check: schtasks /Query /TN KiwoomMomentum
pause
