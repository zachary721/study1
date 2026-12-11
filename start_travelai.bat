@echo off
setlocal
cd /d "%~dp0.." || goto :failed

set "TRAVELAI_LAUNCH_URL=http://127.0.0.1:8765"
set "TRAVELAI_LAUNCH_LOGS=%LOCALAPPDATA%\TravelAI"
call :ready
if not errorlevel 1 goto :open

set "TRAVELAI_LAUNCH_PYTHON=python.exe"
if exist "%~dp0.venv\Scripts\python.exe" set "TRAVELAI_LAUNCH_PYTHON=%~dp0.venv\Scripts\python.exe"
"%TRAVELAI_LAUNCH_PYTHON%" -c "from travelai.main import app; import uvicorn"
if errorlevel 1 (
    echo Install TravelAI's Python dependencies before launching.
    goto :failed
)

powershell.exe -NoProfile -Command "$ErrorActionPreference = 'Stop'; if ([Net.NetworkInformation.IPGlobalProperties]::GetIPGlobalProperties().GetActiveTcpListeners() | Where-Object Port -eq 8765) { Write-Host 'Port 8765 is already in use. Waiting for TravelAI.'; exit }; $logs = $env:TRAVELAI_LAUNCH_LOGS; [IO.Directory]::CreateDirectory($logs) | Out-Null; Start-Process -FilePath $env:TRAVELAI_LAUNCH_PYTHON -WorkingDirectory (Get-Location).Path -ArgumentList '-m uvicorn travelai.main:app --host 127.0.0.1 --port 8765' -WindowStyle Hidden -RedirectStandardOutput (Join-Path $logs 'server.log') -RedirectStandardError (Join-Path $logs 'server-error.log')"
if errorlevel 1 goto :failed

for /l %%I in (1,1,15) do (
    call :ready
    if not errorlevel 1 goto :open
)
echo TravelAI did not answer at %TRAVELAI_LAUNCH_URL%.
goto :failed

:ready
powershell.exe -NoProfile -Command "try { $api = Invoke-RestMethod -Uri ($env:TRAVELAI_LAUNCH_URL + '/openapi.json') -TimeoutSec 1; if ($api.info.title -eq 'TravelAI') { exit 0 } } catch {}; Start-Sleep -Milliseconds 250; exit 1"
exit /b %errorlevel%

:open
start "" "%TRAVELAI_LAUNCH_URL%/"
exit /b %errorlevel%

:failed
echo TravelAI could not start. Server logs, if available: "%TRAVELAI_LAUNCH_LOGS%"
pause
exit /b 1
