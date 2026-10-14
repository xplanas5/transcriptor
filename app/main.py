"""Servidor web de l'aplicació de transcripció."""
import re
from contextlib import asynccontextmanager
from urllib.parse import quote

from html import escape

from fastapi import FastAPI, File, Form, HTTPException, Request, UploadFile
from fastapi.responses import FileResponse, HTMLResponse, RedirectResponse, Response
from fastapi.staticfiles import StaticFiles
from pydantic import BaseModel

from . import export, jobs, notion, structure
from .config import ASR_MODELS, LOGO_CRP, STATIC_DIR, load_settings, save_settings


@asynccontextmanager
async def lifespan(app: FastAPI):
    jobs.start_worker()
    yield


app = FastAPI(title="Transcriptor català", lifespan=lifespan)


def _job_or_404(job_id: str) -> dict:
    try:
        return jobs.get_job(job_id)
    except KeyError:
        raise HTTPException(404, "Transcripció no trobada")


def _transcript_or_409(job_id: str) -> dict:
    transcript = jobs.get_transcript(job_id)
    if transcript is None:
        raise HTTPException(409, "La transcripció encara no està disponible")
    return transcript


# --- Configuració i estat ----------------------------------------------------

@app.get("/api/settings")
def get_settings():
    return {"settings": load_settings(), "asr_models": ASR_MODELS, "modes": structure.MODES,
            "notion_connected": notion.connected()}


@app.put("/api/settings")
def put_settings(changes: dict):
    return {"settings": save_settings(changes)}


@app.get("/api/llm/check")
def llm_check():
    return structure.check_llm(load_settings())


# --- Connexió amb Notion (OAuth + MCP) ----------------------------------------------

@app.get("/api/notion/check")
def notion_check():
    return notion.check(load_settings())


@app.get("/api/notion/login")
def notion_login(request: Request):
    redirect_uri = str(request.url_for("notion_callback"))
    try:
        return RedirectResponse(notion.login_url(redirect_uri))
    except notion.NotionError as e:
        return _notion_page(False, str(e))


@app.get("/api/notion/callback", name="notion_callback")
def notion_callback(code: str = "", state: str = "", error: str = "", error_description: str = ""):
    if error:
        return _notion_page(False, error_description or "S'ha cancel·lat l'inici de sessió.")
    try:
        notion.finish_login(code, state)
    except notion.NotionError as e:
        return _notion_page(False, str(e))
    return _notion_page(True, "Compte de Notion connectat. Ja pots tancar aquesta pestanya.")


def _notion_page(ok: bool, msg: str) -> HTMLResponse:
    # Avisa la finestra de l'aplicació i es tanca sola si pot
    return HTMLResponse(f"""<!doctype html><meta charset="utf-8"><title>Notion</title>
<body style="font-family:system-ui;padding:40px;text-align:center">
<h2>{"✓" if ok else "✗"} {escape(msg)}</h2>
<script>try {{ window.opener && window.opener.postMessage({{notion: {str(ok).lower()}}}, "*"); }} catch (e) {{}}
{"setTimeout(() => window.close(), 1500);" if ok else ""}</script></body>""")


@app.post("/api/notion/logout")
def notion_logout():
    notion.logout()
    save_settings({"notion_parent": "", "notion_parent_title": "", "notion_auto": False})
    return {"ok": True}


@app.get("/api/notion/pages")
def notion_pages(q: str = ""):
    try:
        return notion.search_pages(q)
    except notion.NotionError as e:
        raise HTTPException(502, str(e))


@app.get("/api/notion/browse")
def notion_browse(id: str):
    try:
        return notion.browse(id)
    except notion.NotionError as e:
        raise HTTPException(502, str(e))


# --- Treballs ----------------------------------------------------------------

@app.get("/api/jobs")
def list_jobs():
    return jobs.list_jobs()


@app.post("/api/jobs")
def create_job(file: UploadFile = File(...), title: str = Form(""), initial_prompt: str = Form("")):
    return jobs.create_job(file.filename or "audio", file.file, title, initial_prompt)


@app.get("/api/jobs/{job_id}")
def get_job(job_id: str):
    job = _job_or_404(job_id)
    return {"job": job, "transcript": jobs.get_transcript(job_id)}


class JobPatch(BaseModel):
    title: str


@app.patch("/api/jobs/{job_id}")
def patch_job(job_id: str, patch: JobPatch):
    _job_or_404(job_id)
    return jobs.update_job(job_id, title=patch.title.strip() or "Sense títol")


@app.delete("/api/jobs/{job_id}")
def delete_job(job_id: str):
    _job_or_404(job_id)
    jobs.delete_job(job_id)
    return {"ok": True}


@app.post("/api/jobs/{job_id}/cancel")
def cancel_job(job_id: str):
    _job_or_404(job_id)
    jobs.cancel_job(job_id)
    return {"ok": True}


@app.post("/api/jobs/{job_id}/pause")
def pause_job(job_id: str):
    _job_or_404(job_id)
    jobs.pause_job(job_id)
    return {"ok": True}


@app.post("/api/jobs/{job_id}/resume")
def resume_job(job_id: str):
    job = _job_or_404(job_id)
    if job["status"] != "pausat":
        raise HTTPException(409, "Només es poden continuar transcripcions en pausa")
    jobs.resume_job(job_id)
    return {"ok": True}


@app.post("/api/jobs/{job_id}/retry")
def retry_job(job_id: str):
    job = _job_or_404(job_id)
    if job["status"] not in ("error", "cancel·lat"):
        raise HTTPException(409, "Només es poden reintentar transcripcions fallides o cancel·lades")
    jobs.retry_job(job_id)
    return {"ok": True}


@app.get("/api/jobs/{job_id}/audio")
def get_audio(job_id: str):
    job = _job_or_404(job_id)
    return FileResponse(jobs.job_dir(job_id) / job["audio"])


class SegmentEdits(BaseModel):
    segments: list[dict]


@app.put("/api/jobs/{job_id}/transcript")
def put_transcript(job_id: str, edits: SegmentEdits):
    _job_or_404(job_id)
    _transcript_or_409(job_id)
    return jobs.save_segments(job_id, edits.segments)


# --- Estructuració -------------------------------------------------------------

class StructureRequest(BaseModel):
    instruction: str = ""


@app.post("/api/jobs/{job_id}/structure/{mode}")
def create_structure(job_id: str, mode: str, req: StructureRequest):
    _job_or_404(job_id)
    if mode not in structure.MODES:
        raise HTTPException(404, "Format desconegut")
    try:
        jobs.start_structure(job_id, mode, req.instruction)
    except ValueError as e:
        raise HTTPException(409, str(e))
    return {"ok": True}


@app.get("/api/jobs/{job_id}/structure/{mode}")
def get_structure(job_id: str, mode: str):
    job = _job_or_404(job_id)
    if mode not in structure.MODES:
        raise HTTPException(404, "Format desconegut")
    return {"state": job.get("structures", {}).get(mode), "content": jobs.get_structure(job_id, mode)}


class StructureContent(BaseModel):
    content: str


@app.put("/api/jobs/{job_id}/structure/{mode}")
def put_structure(job_id: str, mode: str, body: StructureContent):
    _job_or_404(job_id)
    if mode not in structure.MODES:
        raise HTTPException(404, "Format desconegut")
    jobs.save_structure(job_id, mode, body.content)
    return {"ok": True}


# --- Notion ------------------------------------------------------------------------

@app.post("/api/jobs/{job_id}/notion")
def send_notion(job_id: str, source: str = "transcripcio"):
    _job_or_404(job_id)
    _transcript_or_409(job_id)
    if source != "transcripcio" and source not in structure.MODES:
        raise HTTPException(404, "Format desconegut")
    if not notion.configured(load_settings()):
        raise HTTPException(409, "Connecta primer el compte de Notion i tria la pàgina de destinació (Configuració › Notion).")
    try:
        jobs.send_to_notion(job_id, source)
    except ValueError as e:
        raise HTTPException(409, str(e))
    return {"ok": True}


# --- Exportació ----------------------------------------------------------------

MEDIA = {
    "txt": "text/plain; charset=utf-8",
    "md": "text/markdown; charset=utf-8",
    "srt": "application/x-subrip; charset=utf-8",
    "vtt": "text/vtt; charset=utf-8",
    "json": "application/json; charset=utf-8",
    "docx": "application/vnd.openxmlformats-officedocument.wordprocessingml.document",
}


_meta = export.job_meta


def _download(content, name: str, fmt: str) -> Response:
    data = content.encode("utf-8") if isinstance(content, str) else content
    return Response(data, media_type=MEDIA[fmt], headers={
        "Content-Disposition": f"attachment; filename*=UTF-8''{quote(name)}"
    })


@app.get("/api/jobs/{job_id}/export")
def export_job(job_id: str, fmt: str = "txt", source: str = "transcripcio", timestamps: bool = False):
    job = _job_or_404(job_id)
    transcript = _transcript_or_409(job_id)
    if fmt not in MEDIA:
        raise HTTPException(400, "Format d'exportació desconegut")
    base = re.sub(r'[\\/:*?"<>|]+', "_", job["title"]).strip() or "transcripcio"
    segments = transcript["segments"]

    if source != "transcripcio":
        if source not in structure.MODES:
            raise HTTPException(404, "Format desconegut")
        content = jobs.get_structure(job_id, source)
        if content is None:
            raise HTTPException(409, "Aquest text estructurat encara no s'ha generat")
        name = f"{base} - {structure.MODES[source]['label']}.{fmt}"
        if fmt == "docx" and source == "acta_crp":
            return _download(export.crp_acta_docx(content, LOGO_CRP), name, fmt)
        if fmt == "docx":
            return _download(export.markdown_docx(job["title"], _meta(job, transcript), content), name, fmt)
        if fmt in ("md", "txt"):
            return _download(content, name, fmt)
        raise HTTPException(400, "Format no disponible per al text estructurat")

    name = f"{base}.{fmt}"
    if fmt == "srt":
        return _download(export.to_srt(segments), name, fmt)
    if fmt == "vtt":
        return _download(export.to_vtt(segments), name, fmt)
    if fmt == "json":
        return _download(export.to_json(job, transcript), name, fmt)
    if fmt == "docx":
        return _download(export.transcript_docx(job["title"], _meta(job, transcript), segments, timestamps),
                         name, fmt)
    text = export.to_txt(segments, timestamps)
    if fmt == "md":
        text = f"# {job['title']}\n\n" + "\n".join(f"> {m}  " for m in _meta(job, transcript)) + "\n\n" + text
    return _download(text, name, fmt)


app.mount("/", StaticFiles(directory=STATIC_DIR, html=True), name="static")
