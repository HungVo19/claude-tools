@echo off
rem Double-click to install claude-tools (or: install.bat --all / install.bat --uninstall)
setlocal
rem "where python" also finds the Microsoft Store stub, which isn't Python: run it to check.
python -c "import sys" >nul 2>&1 && (python "%~dp0install.py" %* & goto :end)
where py >nul 2>&1 && (py -3 "%~dp0install.py" %* & goto :end)
echo Python 3 not found. Install it from https://www.python.org/downloads/
:end
pause
