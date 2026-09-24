@echo off
chcp 65001 >nul
cd /d "%~dp0"
echo Construint dist\Transcriptor\Transcriptor.exe ...
.venv\Scripts\pip install -q pyinstaller
.venv\Scripts\pyinstaller --noconfirm --clean --onedir --console --name Transcriptor --icon app/assets/icona.ico ^
  --add-data "app/static;app/static" --add-data "app/assets;app/assets" ^
  --collect-data faster_whisper --collect-all ctranslate2 --collect-binaries onnxruntime ^
  --collect-submodules uvicorn --hidden-import app.main ^
  --exclude-module tkinter --exclude-module PIL ^
  transcriptor.py
echo.
echo Fet. Copia la carpeta dist\Transcriptor sencera on vulguis.
pause
