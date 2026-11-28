@echo off
rem Starts NEON in voice mode. Double-click it, or put a shortcut to it in
rem shell:startup so Neon starts when you log in. Extra options are passed on,
rem for example:  start-neon.bat --push-to-talk
cd /d "%~dp0"
if not exist ".venv\Scripts\python.exe" (
    echo NEON is not installed yet. See "Setup" in README.md.
    pause
    exit /b 1
)
".venv\Scripts\python.exe" voice.py %*
if errorlevel 1 pause
