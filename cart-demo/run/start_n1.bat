@echo off
chcp 65001 >nul
title cart node1  port 8001
cd /d "%~dp0.."
set NODE_ID=n1
set PORT=8001
python node.py
pause
