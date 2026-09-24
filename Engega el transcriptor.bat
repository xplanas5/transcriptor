@echo off
chcp 65001 >nul
title Transcriptor català
cd /d "%~dp0"

if not exist ".venv\Scripts\python.exe" (
  echo No s'ha trobat l'entorn de Python. Executa primer instalar.bat
  pause
  exit /b 1
)

rem Si l'aplicació ja està en marxa, només obre el navegador
powershell -NoProfile -Command "try { Invoke-WebRequest -UseBasicParsing -TimeoutSec 2 http://127.0.0.1:8765/api/settings | Out-Null; exit 0 } catch { exit 1 }"
if %errorlevel%==0 (
  start "" http://127.0.0.1:8765
  exit /b 0
)

echo ============================================================
echo   Transcriptor català  -  http://127.0.0.1:8765
echo   No tanquis aquesta finestra mentre facis servir l'aplicació.
echo   Per aturar-la, tanca la finestra o prem Ctrl+C.
echo ============================================================
echo.

rem Obre el navegador quan el servidor estigui a punt
start "" /b powershell -NoProfile -WindowStyle Hidden -Command "for ($i=0; $i -lt 60; $i++) { try { Invoke-WebRequest -UseBasicParsing -TimeoutSec 2 http://127.0.0.1:8765/api/settings | Out-Null; Start-Process 'http://127.0.0.1:8765'; break } catch { Start-Sleep 1 } }"

".venv\Scripts\python.exe" -m uvicorn app.main:app --host 127.0.0.1 --port 8765 --log-level warning
echo.
echo L'aplicació s'ha aturat.
pause
