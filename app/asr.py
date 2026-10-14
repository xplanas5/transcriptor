"""Transcripció amb els models faster-whisper del BSC (projecte Aina)."""
import gc
import math
import threading
from pathlib import Path

_model = None
_model_key = None
_lock = threading.Lock()


class Cancelled(Exception):
    pass


# L'àudio es transcriu per blocs perquè el càlcul de l'espectrograma de faster-whisper
# ocupa uns 2 GB per hora d'àudio si es fa d'una sola vegada
SAMPLE_RATE = 16000
BLOCK_SECONDS = 10 * 60
CUT_WINDOW_SECONDS = 30  # el tall entre blocs es fa al punt més silenciós d'aquesta finestra


def _cpu_threads(settings: dict) -> int:
    import psutil
    if settings["cpu_threads"]:
        return settings["cpu_threads"]
    cores = psutil.cpu_count(logical=False) or 4
    # En mode lleuger deixem la meitat dels nuclis lliures per poder treballar amb l'ordinador
    return max(1, cores // 2) if settings["low_resources"] else cores


def _set_priority(low: bool):
    """Baixa la prioritat del procés perquè la resta de programes no s'alenteixin."""
    import psutil
    try:
        proc = psutil.Process()
        if hasattr(psutil, "BELOW_NORMAL_PRIORITY_CLASS"):  # Windows
            proc.nice(psutil.BELOW_NORMAL_PRIORITY_CLASS if low else psutil.NORMAL_PRIORITY_CLASS)
        else:
            proc.nice(10 if low else 0)
    except (psutil.Error, OSError):
        pass


def unload_model():
    """Allibera la memòria del model (uns 2-3 GB) quan no hi ha res a transcriure."""
    global _model, _model_key
    with _lock:
        _model = None
        _model_key = None
    gc.collect()


def _decode_int16(audio_path: str):
    """Descodifica l'àudio a 16 kHz mono en int16 (la meitat de memòria que float32)."""
    import av
    import numpy as np

    resampler = av.audio.resampler.AudioResampler(format="s16", layout="mono", rate=SAMPLE_RATE)
    parts = []
    with av.open(audio_path, mode="r", metadata_errors="ignore") as container:
        for frame in container.decode(audio=0):
            try:
                for out in resampler.resample(frame):
                    parts.append(out.to_ndarray().reshape(-1))
            except av.error.InvalidDataError:
                continue
        for out in resampler.resample(None):
            parts.append(out.to_ndarray().reshape(-1))
    # PyAV no allibera alguns objectes del remostrejador sense el recol·lector (faster-whisper #390)
    del resampler
    gc.collect()
    return np.concatenate(parts) if parts else np.zeros(0, dtype=np.int16)


def _block_bounds(audio, start: int = 0) -> list[tuple[int, int]]:
    """Divideix l'àudio (a partir de la mostra `start`) en blocs, tallant als moments de més silenci."""
    import numpy as np

    total, block = len(audio), BLOCK_SECONDS * SAMPLE_RATE
    win, step = CUT_WINDOW_SECONDS * SAMPLE_RATE, SAMPLE_RATE // 10
    bounds = []
    while total - start > block + win:
        lo = start + block - win
        region = audio[lo:start + block].astype(np.float32)
        energy = np.add.reduceat(region * region, np.arange(0, len(region), step))
        cut = lo + int(np.argmin(energy)) * step + step // 2
        bounds.append((start, cut))
        start = cut
    bounds.append((start, total))
    return bounds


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
    threads = _cpu_threads(settings)
    key = (settings["asr_model"], device, compute, threads)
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
                cpu_threads=threads,
            )
            _model_key = key
        return _model


def transcribe(audio_path: str, settings: dict, initial_prompt: str = "",
               on_progress=None, on_status=None, should_cancel=None,
               done_segments=None, on_segment=None) -> dict:
    """Transcriu l'àudio. Si es passen `done_segments` (feina desada d'una execució anterior),
    continua a partir del final de l'últim segment. `on_segment` rep cada segment nou."""
    _set_priority(settings["low_resources"])
    model = get_model(settings, on_status)
    if on_status:
        on_status("Preparant l'àudio...")
    audio = _decode_int16(audio_path)
    duration = len(audio) / SAMPLE_RATE

    segments = list(done_segments or [])
    resume = segments[-1]["end"] if segments else 0.0
    if on_status:
        on_status(f"Reprenent la transcripció des del minut {int(resume // 60)}..." if resume
                  else "Transcrivint...")
    for start, end in _block_bounds(audio, int(resume * SAMPLE_RATE)):
        if end - start < SAMPLE_RATE // 2:
            continue  # només queda un tros massa curt per tenir parla
        offset = start / SAMPLE_RATE
        chunk = audio[start:end].astype("float32") / 32768.0
        segments_iter, _ = model.transcribe(
            chunk,
            language="ca",
            task="transcribe",
            beam_size=settings["beam_size"],
            vad_filter=settings["vad"],
            vad_parameters={"min_silence_duration_ms": 500},
            word_timestamps=True,
            condition_on_previous_text=False,
            initial_prompt=initial_prompt or None,
        )
        for seg in segments_iter:
            if should_cancel and should_cancel():
                raise Cancelled()
            text = seg.text.strip()
            if not text:
                continue
            segments.append({
                "id": len(segments),
                "start": round(offset + seg.start, 2),
                "end": round(offset + seg.end, 2),
                "text": text,
                "speaker": "",
                # Probabilitat mitjana per token: serveix per marcar fragments a revisar
                "confidence": round(math.exp(seg.avg_logprob), 3),
                "words": [
                    {"start": round(offset + w.start, 2), "end": round(offset + w.end, 2),
                     "word": w.word, "p": round(w.probability, 3)}
                    for w in (seg.words or [])
                ],
            })
            if on_segment:
                on_segment(segments[-1])
            if on_progress and duration:
                on_progress(min((offset + seg.end) / duration, 1.0))
        del chunk, segments_iter
        gc.collect()

    device, compute = resolve_device(settings)
    return {
        "duration": round(duration, 2),
        "model": settings["asr_model"],
        "device": device,
        "compute_type": compute,
        "segments": segments,
    }
