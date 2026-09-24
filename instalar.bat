@echo off
chcp 65001 >nul
cd /d "%~dp0"
echo === Instal·lació del Transcriptor català ===
where py >nul 2>nul || (echo Cal instal·lar Python 3.10-3.12 des de https://www.python.org & pause & exit /b 1)
if not exist .venv (
  py -3.12 -m venv .venv 2>nul || py -3 -m venv .venv
)
.venv\Scripts\python -m pip install --upgrade pip
.venv\Scripts\pip install -r requirements.txt
echo.
echo Descarregant el model de transcripció (uns 3 GB, només la primera vegada)...
.venv\Scripts\python -c "from huggingface_hub import snapshot_download; snapshot_download('BSC-LT/faster-whisper-large-v3-ca-punctuated-3370h')"
echo.
echo Instal·lació completada. Executa «Engega el transcriptor.bat» per obrir l'aplicació.
pause
