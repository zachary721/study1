@echo off
setlocal
cd /d "%~dp0.." || exit /b 1
set "CRAWLER_PYTHON=%~dp0.venv-crawlers\Scripts\python.exe"
if not exist "%CRAWLER_PYTHON%" python -m venv "%~dp0.venv-crawlers"
if errorlevel 1 goto :failed
"%CRAWLER_PYTHON%" -m pip install -r "%~dp0requirements-crawlers.txt"
if errorlevel 1 goto :failed
if exist "C:\Program Files (x86)\Microsoft\Edge\Application\msedge.exe" goto :ready
if exist "C:\Program Files\Microsoft\Edge\Application\msedge.exe" goto :ready
if exist "C:\Program Files\Google\Chrome\Application\chrome.exe" goto :ready
set "PLAYWRIGHT_BROWSERS_PATH=%~dp0.venv-crawlers\browsers"
set "TEMP=%~dp0.venv-crawlers\runtime\temp"
set "TMP=%TEMP%"
if not exist "%TEMP%" mkdir "%TEMP%"
"%CRAWLER_PYTHON%" -m playwright install chromium
if errorlevel 1 goto :failed
:ready
echo TravelAI webpage readers are ready. Restart TravelAI if it is running.
exit /b 0
:failed
echo Reader setup failed. Check the network and Python installation, then retry.
pause
exit /b 1
