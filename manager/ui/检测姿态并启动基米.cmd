@echo off
setlocal
chcp 65001 >nul
start "" "%~dp0CC皮肤管理器.exe" --launch-guard %*
