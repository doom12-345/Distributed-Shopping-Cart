@echo off
chcp 65001 >nul
title cart node3  port 8003
cd /d "%~dp0.."
set "NODE_ID=n3"
set "PORT=8003"
python node.py
pause
