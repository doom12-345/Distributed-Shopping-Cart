@echo off
chcp 65001 >nul
cd /d "%~dp0"
start "cart n1 :8001" start_n1.bat
start "cart n2 :8002" start_n2.bat
start "cart n3 :8003" start_n3.bat
