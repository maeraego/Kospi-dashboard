@echo off
rem Sector ETF momentum 6-3-3 + KOSPI MA40 cash filter - Kiwoom auto trading
rem Scheduled weekdays 09:05 (fix), 15:15 (trade in regular session), 15:45 (verify close).
rem --auto picks the mode from the clock. Real orders only when .env has KIWOOM_LIVE=1.
cd /d "%~dp0"
set PYTHONIOENCODING=utf-8
set PY=C:\python312\python.exe
if not exist trade_log mkdir trade_log
echo ===== %date% %time% ===== >> trade_log\bat.log
"%PY%" kiwoom_trader.py --live --auto >> trade_log\bat.log 2>&1
