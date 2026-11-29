@echo off
chcp 65001 >nul
title cart node2  port 8002
cd /d "%~dp0.."
set "NODE_ID=n2"
set "PORT=8002"
python node.py
pause
