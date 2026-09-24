"""Transcripció amb els models faster-whisper del BSC (projecte Aina)."""
import math
import threading

_model = None
_model_key = None
_lock = threading.Lock()


class Cancelled(Exception):
    pass


def _physical_cores() -> int:
    # Per defecte CTranslate2 només fa servir 4 fils; aprofitem tots els nuclis físics
    import psutil
    return psutil.cpu_count(logical=False) or 4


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
            if on_status:
                on_status("Carregant el model (1-2 minuts; la primera vegada es descarrega, ~3 GB)...")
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
