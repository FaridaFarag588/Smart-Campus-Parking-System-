@echo off
rem Start in the project folder so this shortcut also works when opened from the Desktop.
cd /d "%~dp0"
rem Prefer the Windows Python launcher when it can start a supported Python version.
where py >nul 2>nul
if errorlevel 1 goto fallback
py -3 -c "import sys;sys.exit(sys.version_info < (3,9))" >nul 2>nul
if errorlevel 1 goto fallback
py -3 setup_program.py run_automated_tests.py %*
goto end
:fallback
rem Try the python command directly when the launcher is unavailable.
python setup_program.py run_automated_tests.py %*
:end
set "programExit=%errorlevel%"
pause
exit /b %programExit%
