"""Punt d'entrada de l'executable: engega el servidor i obre el navegador."""
import argparse
import multiprocessing
import sys
import threading
import time
import urllib.request
import webbrowser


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

    print("=" * 62)
    print("  Transcriptor català  -  " + url)
    print("  No tanquis aquesta finestra mentre facis servir l'aplicació.")
    print("  Per aturar-la, tanca la finestra.")
    print("=" * 62)
    print()

    import uvicorn
    from app.main import app

    if not args.no_browser:
        threading.Thread(target=open_when_ready, args=(url,), daemon=True).start()
    try:
        uvicorn.run(app, host="127.0.0.1", port=args.port, log_level="warning")
    except Exception as e:  # noqa: BLE001
        print(f"\nError: {e}")
        input("Prem Retorn per tancar...")
        sys.exit(1)


if __name__ == "__main__":
    multiprocessing.freeze_support()
    main()
