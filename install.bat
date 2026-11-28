@echo off
rem Double-click to install claude-tools (or: install.bat --all / install.bat --uninstall)
setlocal
where python >nul 2>&1 && (python "%~dp0install.py" %* & goto :end)
where py >nul 2>&1 && (py -3 "%~dp0install.py" %* & goto :end)
echo Python 3 not found. Install it from https://www.python.org/downloads/
:end
pause
