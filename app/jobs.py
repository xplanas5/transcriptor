"""Gestió de treballs de transcripció: persistència a disc i cua d'execució."""
import json
import queue
import shutil
import threading
import time
import traceback
import uuid
from pathlib import Path

from . import asr, export, notion, structure
from .config import JOBS_DIR, load_settings

_lock = threading.RLock()
_queue: "queue.Queue[str]" = queue.Queue()
_cancel: set[str] = set()
_pause: set[str] = set()


def job_dir(job_id: str) -> Path:
    # Els identificadors són hex generats per uuid; evita rutes fora de la carpeta
    if not job_id.isalnum():
        raise KeyError(job_id)
    return JOBS_DIR / job_id


def _write_json(path: Path, data):
    tmp = path.with_suffix(".tmp")
    tmp.write_text(json.dumps(data, ensure_ascii=False, indent=2), encoding="utf-8")
    tmp.replace(path)


def get_job(job_id: str) -> dict:
    path = job_dir(job_id) / "job.json"
    if not path.exists():
        raise KeyError(job_id)
    return json.loads(path.read_text(encoding="utf-8"))


def update_job(job_id: str, **changes) -> dict:
    with _lock:
        job = get_job(job_id)
        job.update(changes)
        _write_json(job_dir(job_id) / "job.json", job)
        return job


def list_jobs() -> list[dict]:
    jobs = []
    for d in JOBS_DIR.iterdir():
        try:
            jobs.append(get_job(d.name))
        except (KeyError, json.JSONDecodeError, OSError):
            continue
    return sorted(jobs, key=lambda j: j["created"], reverse=True)


def get_transcript(job_id: str) -> dict | None:
    path = job_dir(job_id) / "transcript.json"
    return json.loads(path.read_text(encoding="utf-8")) if path.exists() else None


def save_segments(job_id: str, edits: list[dict]) -> dict:
    """Desa les correccions de text i parlants fetes a l'editor."""
    with _lock:
        transcript = get_transcript(job_id)
        by_id = {s["id"]: s for s in transcript["segments"]}
        for e in edits:
            seg = by_id.get(e.get("id"))
            if seg is None:
                continue
            if "text" in e and e["text"].strip() != seg["text"]:
                seg["text"] = e["text"].strip()
                seg["edited"] = True
            if "speaker" in e:
                seg["speaker"] = e["speaker"].strip()
        _write_json(job_dir(job_id) / "transcript.json", transcript)
        update_job(job_id, updated=time.time())
        return transcript


# --- Feina parcial ----------------------------------------------------------
# Cada segment transcrit s'afegeix de seguida a parcial.jsonl (una línia per segment), de manera
# que si l'aplicació es tanca o es posa en pausa la transcripció pot continuar on era.

def _partial_path(job_id: str) -> Path:
    return job_dir(job_id) / "parcial.jsonl"


def _load_partial(job_id: str) -> list[dict]:
    path = _partial_path(job_id)
    if not path.exists():
        return []
    segments = []
    for line in path.read_text(encoding="utf-8").splitlines():
        try:
            segments.append(json.loads(line))
        except json.JSONDecodeError:
            break  # última línia a mitges si el programa es va tancar mentre escrivia
    # Es reescriu net perquè els segments nous no quedin darrere d'una línia trencada
    path.write_text("".join(json.dumps(s, ensure_ascii=False) + "\n" for s in segments),
                    encoding="utf-8")
    return segments


def _append_partial(job_id: str, segment: dict):
    with _partial_path(job_id).open("a", encoding="utf-8") as f:
        f.write(json.dumps(segment, ensure_ascii=False) + "\n")


def _drop_partial(job_id: str):
    _partial_path(job_id).unlink(missing_ok=True)


def create_job(filename: str, fileobj, title: str, initial_prompt: str) -> dict:
    job_id = uuid.uuid4().hex[:12]
    d = job_dir(job_id)
    d.mkdir(parents=True)
    ext = Path(filename).suffix.lower() or ".bin"
    audio = d / f"audio{ext}"
    with audio.open("wb") as f:
        shutil.copyfileobj(fileobj, f)
    job = {
        "id": job_id,
        "title": title.strip() or Path(filename).stem,
        "filename": filename,
        "audio": audio.name,
        "initial_prompt": initial_prompt.strip(),
        "status": "en_cua",
        "message": "En cua",
        "progress": 0.0,
        "created": time.time(),
        "updated": time.time(),
        "duration": None,
        "elapsed": None,
        "error": None,
        "structures": {},
    }
    _write_json(d / "job.json", job)
    _queue.put(job_id)
    return job


def cancel_job(job_id: str):
    job = get_job(job_id)
    if job["status"] in ("en_cua", "processant", "pausat"):
        _cancel.add(job_id)
        if job["status"] != "processant":
            _drop_partial(job_id)
            update_job(job_id, status="cancel·lat", message="Cancel·lat", progress=0.0)


def pause_job(job_id: str):
    job = get_job(job_id)
    if job["status"] == "processant":
        _pause.add(job_id)
    elif job["status"] == "en_cua":
        update_job(job_id, status="pausat", message=_paused_message(job["progress"]))


def resume_job(job_id: str):
    _pause.discard(job_id)
    _cancel.discard(job_id)
    update_job(job_id, status="en_cua", message="En cua (continuarà on s'havia quedat)", error=None)
    _queue.put(job_id)


def _paused_message(progress: float) -> str:
    return f"En pausa ({progress * 100:.0f}% fet)" if progress else "En pausa"


def delete_job(job_id: str):
    _cancel.add(job_id)
    shutil.rmtree(job_dir(job_id), ignore_errors=True)


def retry_job(job_id: str):
    # Després d'un error es conserva la feina parcial; després de cancel·lar ja s'ha esborrat
    _cancel.discard(job_id)
    update_job(job_id, status="en_cua", message="En cua", error=None,
               progress=get_job(job_id)["progress"] if _partial_path(job_id).exists() else 0.0)
    _queue.put(job_id)


def _run(job_id: str):
    job = get_job(job_id)
    if job_id in _cancel or job["status"] != "en_cua":
        _cancel.discard(job_id)
        return
    settings = load_settings()
    started = time.time()
    done = _load_partial(job_id)
    # Temps de processament acumulat de les execucions anteriors (pauses i errors)
    prev_elapsed = (job.get("elapsed") or 0.0) if done else 0.0
    update_job(job_id, status="processant", message="Preparant...",
               progress=job["progress"] if done else 0.0)
    first_p = []

    def elapsed():
        return round(prev_elapsed + time.time() - started, 1)

    def on_progress(p):
        msg = f"Transcrivint... {p * 100:.0f}%"
        if not first_p:
            first_p.append(p)  # en reprendre, l'estimació només compta la feina d'aquesta sessió
        if p - first_p[0] > 0.03 and p < 0.98:
            remaining = (time.time() - started) / (p - first_p[0]) * (1 - p)
            msg += f" · queden ~{max(1, round(remaining / 60))} min"
        update_job(job_id, progress=round(p, 4), message=msg)

    try:
        result = asr.transcribe(
            str(job_dir(job_id) / job["audio"]), settings, job["initial_prompt"],
            on_progress=on_progress,
            on_status=lambda m: update_job(job_id, message=m),
            should_cancel=lambda: job_id in _cancel or job_id in _pause,
            done_segments=done,
            on_segment=lambda seg: _append_partial(job_id, seg),
        )
        _write_json(job_dir(job_id) / "transcript.json", result)
        _drop_partial(job_id)
        update_job(job_id, status="completat", message="Completat", progress=1.0,
                   duration=result["duration"], elapsed=elapsed(), updated=time.time())
        if settings.get("notion_auto") and notion.configured(settings):
            send_to_notion(job_id, "transcripcio")
    except asr.Cancelled:
        if not job_dir(job_id).exists():
            return  # eliminat mentre es transcrivia
        if job_id in _pause and job_id not in _cancel:
            job = update_job(job_id, elapsed=elapsed())
            update_job(job_id, status="pausat", message=_paused_message(job["progress"]))
        else:
            _drop_partial(job_id)
            update_job(job_id, status="cancel·lat", message="Cancel·lat", progress=0.0)
    except Exception as e:  # noqa: BLE001 — qualsevol error es mostra a l'usuari
        traceback.print_exc()
        if job_dir(job_id).exists():
            update_job(job_id, status="error", message="Error", error=str(e), elapsed=elapsed())
    finally:
        _cancel.discard(job_id)
        _pause.discard(job_id)


def _worker():
    while True:
        job_id = _queue.get()
        try:
            if job_dir(job_id).exists():
                _run(job_id)
        except Exception:  # noqa: BLE001
            traceback.print_exc()
        if _queue.empty() and load_settings()["low_resources"]:
            asr.unload_model()


def start_worker():
    # Els treballs que s'havien quedat a mitges (aplicació tancada) tornen a la cua
    for job in sorted(list_jobs(), key=lambda j: j["created"]):
        if job["status"] in ("en_cua", "processant"):
            resumes = _partial_path(job["id"]).exists()
            update_job(job["id"], status="en_cua",
                       message="En cua (continuarà on s'havia quedat)" if resumes else "En cua",
                       progress=job["progress"] if resumes else 0.0)
            _queue.put(job["id"])
        for mode, st in job.get("structures", {}).items():
            if st.get("status") == "processant":
                _set_structure(job["id"], mode, status="error", error="Interromput")
        for source, st in job.get("notion", {}).items():
            if st.get("status") == "enviant":
                _set_notion(job["id"], source, status="error", error="Interromput")
    threading.Thread(target=_worker, daemon=True).start()


# --- Estructuració ---------------------------------------------------------

def _set_structure(job_id: str, mode: str, **changes):
    with _lock:
        job = get_job(job_id)
        st = job.setdefault("structures", {}).setdefault(mode, {})
        st.update(changes)
        _write_json(job_dir(job_id) / "job.json", job)


def structure_path(job_id: str, mode: str) -> Path:
    if mode not in structure.MODES:
        raise KeyError(mode)
    return job_dir(job_id) / f"estructura_{mode}.md"


def get_structure(job_id: str, mode: str) -> str | None:
    path = structure_path(job_id, mode)
    return path.read_text(encoding="utf-8") if path.exists() else None


def save_structure(job_id: str, mode: str, content: str):
    structure_path(job_id, mode).write_text(content, encoding="utf-8")
    _set_structure(job_id, mode, status="completat", edited=True, updated=time.time())


def start_structure(job_id: str, mode: str, instruction: str = ""):
    info = structure.MODES[mode]
    transcript = get_transcript(job_id)
    if transcript is None:
        raise ValueError("La transcripció encara no està disponible.")
    segments = transcript["segments"]

    if not info["llm"]:
        structure_path(job_id, mode).write_text(structure.paragraphs(segments), encoding="utf-8")
        _set_structure(job_id, mode, status="completat", progress=1.0, error=None,
                       updated=time.time(), edited=False)
        return

    settings = load_settings()
    _set_structure(job_id, mode, status="processant", progress=0.0, error=None,
                   instruction=instruction, started=time.time())

    def run():
        try:
            content = structure.run_llm(
                mode, segments, settings, instruction,
                on_progress=lambda p: _set_structure(job_id, mode, progress=round(p, 3)),
            )
            structure_path(job_id, mode).write_text(content, encoding="utf-8")
            _set_structure(job_id, mode, status="completat", progress=1.0,
                           updated=time.time(), edited=False, model=settings["llm_model"])
        except Exception as e:  # noqa: BLE001
            traceback.print_exc()
            _set_structure(job_id, mode, status="error", error=str(e))

    threading.Thread(target=run, daemon=True).start()


# --- Notion ------------------------------------------------------------------

def _set_notion(job_id: str, source: str, **changes):
    with _lock:
        job = get_job(job_id)
        job.setdefault("notion", {}).setdefault(source, {}).update(changes)
        _write_json(job_dir(job_id) / "job.json", job)


def send_to_notion(job_id: str, source: str = "transcripcio"):
    """Crea una pàgina a Notion amb la transcripció (o un text estructurat) en segon pla."""
    job = get_job(job_id)
    transcript = get_transcript(job_id)
    if transcript is None:
        raise ValueError("La transcripció encara no està disponible.")
    if source == "transcripcio":
        title, content = job["title"], structure.paragraphs(transcript["segments"])
    else:
        content = get_structure(job_id, source)
        if content is None:
            raise ValueError("Aquest text estructurat encara no s'ha generat.")
        title = f"{job['title']} - {structure.MODES[source]['label']}"
    if job.get("notion", {}).get(source, {}).get("status") == "enviant":
        raise ValueError("Ja s'està enviant a Notion.")
    settings = load_settings()
    _set_notion(job_id, source, status="enviant", error=None)

    def run():
        try:
            url = notion.create_page(settings, title, export.job_meta(job, transcript), content)
            _set_notion(job_id, source, status="enviat", url=url, sent=time.time())
        except Exception as e:  # noqa: BLE001
            traceback.print_exc()
            if job_dir(job_id).exists():
                _set_notion(job_id, source, status="error", error=str(e))

    threading.Thread(target=run, daemon=True).start()
