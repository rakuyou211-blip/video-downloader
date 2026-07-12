@echo off
rem ASCII-only launcher for the video downloader GUI
rem Tries: py launcher -> python on PATH (pythonw preferred, no console window)
setlocal
set "DIR=%~dp0"
set "PYW="
for /f "delims=" %%i in ('py -c "import sys,os;print(os.path.join(os.path.dirname(sys.executable),'pythonw.exe'))" 2^>nul') do set "PYW=%%i"
if not defined PYW for /f "delims=" %%i in ('python -c "import sys,os;print(os.path.join(os.path.dirname(sys.executable),'pythonw.exe'))" 2^>nul') do set "PYW=%%i"
if defined PYW if exist "%PYW%" (
    start "" "%PYW%" "%DIR%video_downloader.py"
    goto :done
)
rem Verify a real Python by executing it (the Microsoft Store alias exits nonzero here)
python -c "import sys" >nul 2>nul
if %errorlevel%==0 (
    start "" python "%DIR%video_downloader.py"
) else (
    echo Python 3 was not found.
    echo Please install it from https://www.python.org/downloads/
    echo or run setup.bat first.
    pause
)
:done
endlocal
