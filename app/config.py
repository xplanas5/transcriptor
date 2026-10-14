"""Configuració i rutes de l'aplicació."""
import json
import sys
import threading
from pathlib import Path

if getattr(sys, "frozen", False):
    # Executable de PyInstaller: les dades van al costat del .exe i els recursos a _MEIPASS
    BASE_DIR = Path(sys.executable).resolve().parent
    APP_DIR = Path(sys._MEIPASS) / "app"
else:
    BASE_DIR = Path(__file__).resolve().parent.parent
    APP_DIR = Path(__file__).resolve().parent
DATA_DIR = BASE_DIR / "dades"
JOBS_DIR = DATA_DIR / "treballs"
SETTINGS_FILE = DATA_DIR / "configuracio.json"
STATIC_DIR = APP_DIR / "static"
LOGO_CRP = APP_DIR / "assets" / "logo-crp-osona.png"

JOBS_DIR.mkdir(parents=True, exist_ok=True)

# Models de reconeixement de parla del kit Aina (BSC) en format CTranslate2
ASR_MODELS = {
    "BSC-LT/faster-whisper-large-v3-ca-punctuated-3370h": "Whisper large-v3 català amb puntuació (recomanat)",
    "BSC-LT/faster-whisper-bsc-large-v3-cat": "Whisper large-v3 català BSC (sense puntuació)",
    "projecte-aina/faster-whisper-large-v3-ca-3catparla": "Whisper large-v3 3CatParla (sense puntuació)",
}

DEFAULTS = {
    "asr_model": "BSC-LT/faster-whisper-large-v3-ca-punctuated-3370h",
    "device": "auto",          # auto | cpu | cuda
    "compute_type": "auto",    # auto | int8 | float16 | int8_float16 | float32
    "cpu_threads": 0,          # 0 = automàtic
    # Mode lleuger: meitat de nuclis, prioritat baixa i model fora de la memòria en acabar
    "low_resources": True,
    "beam_size": 5,
    "vad": True,
    # Qualsevol servidor compatible amb l'API d'OpenAI (Ollama, LM Studio, vLLM...)
    "llm_base_url": "http://localhost:11434/v1",
    "llm_model": "hf.co/mradermacher/salamandra-7b-instruct-2606-GGUF:Q4_K_M",
    "llm_api_key": "",
    "llm_chunk_chars": 8000,
    "llm_temperature": 0.2,
    # Notion (via MCP): pàgina on es desen les transcripcions. Els tokens van a dades/notion.json
    "notion_parent": "",
    "notion_parent_title": "",
    "notion_auto": False,
}

_lock = threading.Lock()


def load_settings() -> dict:
    settings = dict(DEFAULTS)
    if SETTINGS_FILE.exists():
        try:
            settings.update(json.loads(SETTINGS_FILE.read_text(encoding="utf-8")))
        except (OSError, json.JSONDecodeError):
            pass
    return settings


def save_settings(changes: dict) -> dict:
    with _lock:
        settings = load_settings()
        for key, value in changes.items():
            if key in DEFAULTS:
                settings[key] = type(DEFAULTS[key])(value)
        SETTINGS_FILE.write_text(json.dumps(settings, indent=2, ensure_ascii=False), encoding="utf-8")
        return settings
