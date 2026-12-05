@echo off
cd /d "%~dp0"
if exist "%~dp0..\NetBonder_Portable\runtime\pythonw.exe" (
    start "" "%~dp0..\NetBonder_Portable\runtime\pythonw.exe" -I "%~dp0NetBonder.py"
) else (
    start "" pyw.exe "%~dp0NetBonder.py"
)
