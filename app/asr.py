"""Transcripció amb els models faster-whisper del BSC (projecte Aina)."""
import math
import threading
from pathlib import Path

_model = None
_model_key = None
_lock = threading.Lock()


class Cancelled(Exception):
    pass


def _physical_cores() -> int:
    # Per defecte CTranslate2 només fa servir 4 fils; aprofitem tots els nuclis físics
    import psutil
    return psutil.cpu_count(logical=False) or 4


def _ensure_downloaded(repo: str, on_status=None):
    """Descarrega el model la primera vegada, informant del progrés."""
    from huggingface_hub import HfApi, constants, snapshot_download, try_to_load_from_cache

    if "/" not in repo or Path(repo).exists():
        return  # ruta local
    if isinstance(try_to_load_from_cache(repo, "model.bin"), str):
        return
    try:
        info = HfApi().model_info(repo, files_metadata=True)
        total = sum(f.size or 0 for f in info.siblings) or 1
    except Exception as e:  # noqa: BLE001
        raise RuntimeError(
            f"No s'ha pogut connectar amb huggingface.co per descarregar el model ({e}). "
            "Comprova la connexió a internet o el proxy de la xarxa."
        ) from e

    cache = Path(constants.HF_HUB_CACHE) / f"models--{repo.replace('/', '--')}"
    result: dict = {}

    def run():
        try:
            snapshot_download(repo)
        except Exception as e:  # noqa: BLE001
            result["error"] = e

    t = threading.Thread(target=run, daemon=True)
    t.start()
    while t.is_alive():
        t.join(2)
        if on_status:
            done = sum(f.stat().st_size for f in cache.rglob("*") if f.is_file()) if cache.exists() else 0
            on_status(f"Descarregant el model (només la primera vegada): "
                      f"{done / 2**30:.1f} de {total / 2**30:.1f} GB")
    if "error" in result:
        raise RuntimeError(
            f"La descàrrega del model ha fallat ({result['error']}). "
            "Comprova la connexió, el proxy i l'espai lliure al disc, i torna-ho a provar."
        )


def resolve_device(settings: dict) -> tuple[str, str]:
    import ctranslate2

    device = settings["device"]
    if device == "auto":
        device = "cuda" if ctranslate2.get_cuda_device_count() > 0 else "cpu"
    compute = settings["compute_type"]
    if compute == "auto":
        compute = "float16" if device == "cuda" else "int8"
    return device, compute


def get_model(settings: dict, on_status=None):
    """Carrega (i desa en memòria) el model. La primera vegada el descarrega de Hugging Face."""
    global _model, _model_key
    from faster_whisper import WhisperModel

    device, compute = resolve_device(settings)
    key = (settings["asr_model"], device, compute, settings["cpu_threads"])
    with _lock:
        if _model is None or _model_key != key:
            _model = None
            _ensure_downloaded(settings["asr_model"], on_status)
            if on_status:
                on_status("Carregant el model a la memòria (1-2 minuts)...")
            _model = WhisperModel(
                settings["asr_model"],
                device=device,
                compute_type=compute,
                cpu_threads=settings["cpu_threads"] or _physical_cores(),
            )
            _model_key = key
        return _model


def transcribe(audio_path: str, settings: dict, initial_prompt: str = "",
               on_progress=None, on_status=None, should_cancel=None) -> dict:
    model = get_model(settings, on_status)
    if on_status:
        on_status("Transcrivint...")

    segments_iter, info = model.transcribe(
        audio_path,
        language="ca",
        task="transcribe",
        beam_size=settings["beam_size"],
        vad_filter=settings["vad"],
        vad_parameters={"min_silence_duration_ms": 500},
        word_timestamps=True,
        condition_on_previous_text=False,
        initial_prompt=initial_prompt or None,
    )

    duration = info.duration or 0
    segments = []
    for seg in segments_iter:
        if should_cancel and should_cancel():
            raise Cancelled()
        text = seg.text.strip()
        if not text:
            continue
        segments.append({
            "id": len(segments),
            "start": round(seg.start, 2),
            "end": round(seg.end, 2),
            "text": text,
            "speaker": "",
            # Probabilitat mitjana per token: serveix per marcar fragments a revisar
            "confidence": round(math.exp(seg.avg_logprob), 3),
            "words": [
                {"start": round(w.start, 2), "end": round(w.end, 2), "word": w.word,
                 "p": round(w.probability, 3)}
                for w in (seg.words or [])
            ],
        })
        if on_progress and duration:
            on_progress(min(seg.end / duration, 1.0))

    device, compute = resolve_device(settings)
    return {
        "duration": duration,
        "model": settings["asr_model"],
        "device": device,
        "compute_type": compute,
        "segments": segments,
    }
