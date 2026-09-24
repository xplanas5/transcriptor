"""Punt d'entrada de l'executable: comprova l'entorn, engega el servidor i obre el navegador."""
import argparse
import multiprocessing
import os
import shutil
import sys
import threading
import time
import traceback
import urllib.request
import webbrowser
from pathlib import Path

MODEL_REPO = "BSC-LT/faster-whisper-large-v3-ca-punctuated-3370h"


class Tee:
    """Escriu alhora a la consola i al fitxer de registre."""

    def __init__(self, *streams):
        self.streams = [s for s in streams if s is not None]

    def write(self, data):
        for s in self.streams:
            try:
                s.write(data)
                s.flush()
            except (OSError, ValueError):
                pass

    def flush(self):
        for s in self.streams:
            try:
                s.flush()
            except (OSError, ValueError):
                pass

    def isatty(self):
        return False


def base_dir() -> Path:
    if getattr(sys, "frozen", False):
        return Path(sys.executable).resolve().parent
    return Path(__file__).resolve().parent


def is_running(url: str) -> bool:
    try:
        with urllib.request.urlopen(url + "/api/settings", timeout=2) as r:
            return r.status == 200
    except OSError:
        return False


def open_when_ready(url: str):
    for _ in range(120):
        if is_running(url):
            webbrowser.open(url)
            return
        time.sleep(1)


def check(label: str, fn) -> bool:
    try:
        detail = fn()
        print(f"  [ OK ] {label}" + (f": {detail}" if detail else ""))
        return True
    except Exception as e:  # noqa: BLE001
        print(f"  [ERROR] {label}: {e}")
        return False


def diagnostics() -> bool:
    """Comprovacions bàsiques. Retorna False si hi ha un problema que impedeix funcionar."""
    print("Comprovant l'entorn...")
    ok = True
    root = base_dir()

    if getattr(sys, "frozen", False) and not (root / "_internal").is_dir():
        print("  [ERROR] No es troba la carpeta _internal al costat de Transcriptor.exe.")
        print("          Cal copiar la carpeta Transcriptor sencera, no només l'executable.")
        return False

    def writable():
        d = root / "dades"
        d.mkdir(exist_ok=True)
        probe = d / ".prova"
        probe.write_text("ok")
        probe.unlink()
        return str(d)
    ok &= check("Carpeta de dades amb permís d'escriptura", writable)

    def engine():
        import ctranslate2
        return f"CTranslate2 {ctranslate2.__version__}, {ctranslate2.get_cuda_device_count()} GPU CUDA"
    ok &= check("Motor de transcripció", engine)

    def decoder():
        import av
        return f"PyAV {av.__version__}"
    ok &= check("Descodificador d'àudio", decoder)

    def vad():
        import onnxruntime
        return f"onnxruntime {onnxruntime.__version__}"
    ok &= check("Detector de veu (VAD)", vad)

    def memory():
        import psutil
        total = psutil.virtual_memory().total / 2**30
        if total < 7:
            print(f"  [AVÍS] Només hi ha {total:.1f} GB de RAM. El model gran en necessita uns 3-4 GB "
                  "lliures; tanca altres programes o pot fallar.")
        return f"{total:.1f} GB, {psutil.cpu_count(logical=False)} nuclis"
    check("Memòria i processador", memory)

    def model():
        from huggingface_hub import try_to_load_from_cache
        found = try_to_load_from_cache(MODEL_REPO, "model.bin")
        if isinstance(found, str):
            return "ja descarregat"
        free = shutil.disk_usage(Path.home()).free / 2**30
        if free < 4:
            raise RuntimeError(f"no descarregat i només queden {free:.1f} GB lliures (en calen uns 4)")
        with urllib.request.urlopen(f"https://huggingface.co/api/models/{MODEL_REPO}", timeout=10):
            pass
        return "es descarregarà a la primera transcripció (uns 3 GB)"
    if not check("Model de transcripció", model):
        print("          Sense accés a huggingface.co no es pot descarregar el model.")
        print("          Si la xarxa té proxy, defineix HTTPS_PROXY o copia la carpeta")
        print(f"          {Path.home() / '.cache' / 'huggingface'} d'un ordinador on ja funcioni.")
    print()
    return ok


def main():
    parser = argparse.ArgumentParser(description="Transcriptor català")
    parser.add_argument("--port", type=int, default=8765)
    parser.add_argument("--no-browser", action="store_true", help="No obris el navegador")
    args = parser.parse_args()
    url = f"http://127.0.0.1:{args.port}"

    # Si ja està en marxa (per exemple, doble clic dues vegades), només obre el navegador
    if is_running(url):
        webbrowser.open(url)
        return

    log_path = base_dir() / "dades" / "registre.log"
    try:
        log_path.parent.mkdir(parents=True, exist_ok=True)
        log = open(log_path, "a", encoding="utf-8")
        log.write(f"\n===== {time.strftime('%Y-%m-%d %H:%M:%S')} =====\n")
        sys.stdout = Tee(sys.__stdout__, log)
        sys.stderr = Tee(sys.__stderr__, log)
    except OSError:
        pass

    print("=" * 66)
    print("  Transcriptor català  -  " + url)
    print("  No tanquis aquesta finestra mentre facis servir l'aplicació.")
    print("  Per aturar-la, tanca la finestra.")
    print("=" * 66)
    print()

    if not diagnostics():
        print(f"Hi ha problemes que impedeixen engegar l'aplicació. Registre: {log_path}")
        input("Prem Retorn per tancar...")
        sys.exit(1)

    try:
        import uvicorn
        from app.main import app

        if not args.no_browser:
            threading.Thread(target=open_when_ready, args=(url,), daemon=True).start()
        print(f"Aplicació en marxa. Si el navegador no s'obre, ves a {url}\n")
        uvicorn.run(app, host="127.0.0.1", port=args.port, log_level="warning", log_config=None)
    except (Exception, SystemExit):  # noqa: BLE001 — uvicorn fa sys.exit si el port està ocupat
        traceback.print_exc()
        print(f"\nL'aplicació s'ha aturat per un error. Registre: {log_path}")
        input("Prem Retorn per tancar...")
        sys.exit(1)


if __name__ == "__main__":
    multiprocessing.freeze_support()
    os.environ.setdefault("HF_HUB_DISABLE_SYMLINKS_WARNING", "1")
    main()
