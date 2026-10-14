"""Connexió amb Notion a través del seu servidor MCP oficial (mcp.notion.com).

L'usuari inicia sessió amb OAuth des del navegador (no cal crear cap integració ni token):
l'aplicació es registra sola com a client (registre dinàmic) i fa servir PKCE.
"""
import base64
import hashlib
import html
import json
import re
import secrets
import threading
import time
from urllib.parse import urlencode

import httpx

from .config import DATA_DIR

MCP_URL = "https://mcp.notion.com/mcp"
AUTH_SERVER = "https://mcp.notion.com"
STATE_FILE = DATA_DIR / "notion.json"
CLIENT_NAME = "Transcriptor català"

_lock = threading.Lock()
_meta_cache: dict = {}


class NotionError(Exception):
    pass


class _Transient(NotionError):
    """Error intern de Notion que sol desaparèixer en tornar-ho a provar."""


# --- Estat desat (client registrat i tokens) ----------------------------------------------

def _load() -> dict:
    try:
        return json.loads(STATE_FILE.read_text(encoding="utf-8"))
    except (OSError, json.JSONDecodeError):
        return {}


def _save(data: dict):
    STATE_FILE.write_text(json.dumps(data, indent=2, ensure_ascii=False), encoding="utf-8")


def connected() -> bool:
    return bool(_load().get("refresh_token") or _load().get("access_token"))


def configured(settings: dict) -> bool:
    return connected() and bool(settings.get("notion_parent"))


def logout():
    with _lock:
        data = _load()
        for k in ("access_token", "refresh_token", "expires_at", "workspace"):
            data.pop(k, None)
        _save(data)


# --- OAuth -----------------------------------------------------------------------------------

def _server_meta() -> dict:
    if not _meta_cache:
        try:
            r = httpx.get(f"{AUTH_SERVER}/.well-known/oauth-authorization-server", timeout=15)
            r.raise_for_status()
            _meta_cache.update(r.json())
        except (httpx.HTTPError, ValueError) as e:
            raise NotionError(f"No s'ha pogut connectar amb Notion: {e}") from e
    return _meta_cache


def _client_id(redirect_uri: str) -> str:
    """Registra l'aplicació com a client OAuth (un cop per adreça de retorn)."""
    data = _load()
    clients = data.setdefault("clients", {})
    if redirect_uri in clients:
        return clients[redirect_uri]
    try:
        r = httpx.post(_server_meta()["registration_endpoint"], timeout=15, json={
            "client_name": CLIENT_NAME,
            "redirect_uris": [redirect_uri],
            "grant_types": ["authorization_code", "refresh_token"],
            "response_types": ["code"],
            "token_endpoint_auth_method": "none",
        })
    except httpx.HTTPError as e:
        raise NotionError(f"No s'ha pogut registrar l'aplicació a Notion: {e}") from e
    if r.status_code >= 400:
        raise NotionError(f"Notion no ha acceptat el registre de l'aplicació: {r.text[:300]}")
    clients[redirect_uri] = r.json()["client_id"]
    _save(data)
    return clients[redirect_uri]


def login_url(redirect_uri: str) -> str:
    with _lock:
        client_id = _client_id(redirect_uri)
        verifier = secrets.token_urlsafe(64)
        challenge = base64.urlsafe_b64encode(hashlib.sha256(verifier.encode()).digest()).rstrip(b"=").decode()
        state = secrets.token_urlsafe(24)
        data = _load()
        data["pending"] = {"state": state, "verifier": verifier, "redirect_uri": redirect_uri,
                           "client_id": client_id}
        _save(data)
    return _server_meta()["authorization_endpoint"] + "?" + urlencode({
        "response_type": "code",
        "client_id": client_id,
        "redirect_uri": redirect_uri,
        "code_challenge": challenge,
        "code_challenge_method": "S256",
        "state": state,
        "resource": "https://mcp.notion.com",
    })


def _store_tokens(data: dict, tok: dict):
    data["access_token"] = tok["access_token"]
    if tok.get("refresh_token"):
        data["refresh_token"] = tok["refresh_token"]
    data["expires_at"] = time.time() + int(tok.get("expires_in") or 3600) - 60


def finish_login(code: str, state: str):
    with _lock:
        data = _load()
        pending = data.get("pending") or {}
        if not code or state != pending.get("state"):
            raise NotionError("La resposta de Notion no correspon a cap inici de sessió pendent. Torna-ho a provar.")
        try:
            r = httpx.post(_server_meta()["token_endpoint"], timeout=15, data={
                "grant_type": "authorization_code",
                "code": code,
                "redirect_uri": pending["redirect_uri"],
                "client_id": pending["client_id"],
                "code_verifier": pending["verifier"],
            })
            r.raise_for_status()
        except httpx.HTTPError as e:
            raise NotionError(f"Notion no ha acceptat l'inici de sessió: {e}") from e
        _store_tokens(data, r.json())
        data["client_id"] = pending["client_id"]
        data.pop("pending", None)
        _save(data)


def _access_token(force_refresh: bool = False) -> str:
    with _lock:
        data = _load()
        if not data.get("access_token"):
            raise NotionError("No hi ha cap compte de Notion connectat (Configuració › Notion).")
        if force_refresh or time.time() >= data.get("expires_at", 0):
            if not data.get("refresh_token"):
                raise NotionError("La sessió de Notion ha caducat. Torna a connectar el compte.")
            try:
                r = httpx.post(_server_meta()["token_endpoint"], timeout=15, data={
                    "grant_type": "refresh_token",
                    "refresh_token": data["refresh_token"],
                    "client_id": data["client_id"],
                })
                r.raise_for_status()
            except httpx.HTTPError as e:
                raise NotionError("La sessió de Notion ha caducat. Torna a connectar el compte.") from e
            _store_tokens(data, r.json())
            _save(data)
        return data["access_token"]


# --- Client MCP (Streamable HTTP) ---------------------------------------------------------

def _parse_rpc(r: httpx.Response, rpc_id: int) -> dict:
    """La resposta pot ser JSON directe o un flux SSE amb un o més missatges."""
    if "text/event-stream" in r.headers.get("content-type", ""):
        for line in r.text.splitlines():
            if line.startswith("data:"):
                try:
                    msg = json.loads(line[5:].strip())
                except json.JSONDecodeError:
                    continue
                if msg.get("id") == rpc_id:
                    return msg
        raise NotionError("Resposta inesperada del servidor de Notion.")
    return r.json()


class _Session:
    def __init__(self, token: str):
        self.client = httpx.Client(timeout=120)
        self.headers = {"Authorization": f"Bearer {token}",
                        "Accept": "application/json, text/event-stream",
                        "Content-Type": "application/json"}
        self.next_id = 0

    def _post(self, payload: dict) -> httpx.Response:
        r = self.client.post(MCP_URL, headers=self.headers, json=payload)
        if r.status_code == 401:
            raise PermissionError
        if r.status_code >= 400:
            raise NotionError(f"Error del servidor de Notion ({r.status_code}): {r.text[:300]}")
        return r

    def rpc(self, method: str, params: dict) -> dict:
        self.next_id += 1
        r = self._post({"jsonrpc": "2.0", "id": self.next_id, "method": method, "params": params})
        if sid := r.headers.get("mcp-session-id"):
            self.headers["Mcp-Session-Id"] = sid
        msg = _parse_rpc(r, self.next_id)
        if "error" in msg:
            raise NotionError(f"Notion: {msg['error'].get('message', msg['error'])}")
        return msg["result"]

    def open(self):
        self.rpc("initialize", {"protocolVersion": "2025-06-18", "capabilities": {},
                                "clientInfo": {"name": CLIENT_NAME, "version": "1.0"}})
        self._post({"jsonrpc": "2.0", "method": "notifications/initialized"})
        tools = self.rpc("tools/list", {}).get("tools", [])
        self.tools = {t["name"] for t in tools}

    def tool(self, suffix: str) -> str:
        # Prioritza el nom exacte: «search» no ha de triar «notion-ai-search»
        for name in (f"notion-{suffix}", suffix):
            if name in self.tools:
                return name
        raise NotionError(f"El servidor de Notion no ofereix l'eina «{suffix}».")

    def call(self, name: str, args: dict) -> str:
        result = self.rpc("tools/call", {"name": name, "arguments": args})
        text = "\n".join(c.get("text", "") for c in result.get("content", []) if c.get("type") == "text")
        if not result.get("isError"):
            return text
        data = _json(text)
        msg = data.get("message") if isinstance(data, dict) else None
        error = _Transient if "internal_server_error" in text else NotionError
        raise error(f"Notion: {msg or text[:500]}")


def _with_session(fn, retries: int = 0):
    """Obre una sessió MCP i, si el token ha caducat, el renova i ho torna a provar un cop.

    Amb `retries` (només per a lectures), els errors interns de Notion es reintenten amb una
    sessió nova: Notion els retorna a ratxes que afecten tota una sessió.
    """
    refreshed = force = False
    attempt = 0
    while True:
        s = _Session(_access_token(force_refresh=force))
        force = False
        try:
            s.open()
            return fn(s)
        except PermissionError:
            if refreshed:
                raise NotionError("Notion ha rebutjat la sessió. Torna a connectar el compte.")
            refreshed = force = True
        except _Transient:
            if attempt >= retries:
                raise
            attempt += 1
            time.sleep(min(4, attempt))
        except httpx.HTTPError as e:
            raise NotionError(f"No s'ha pogut connectar amb Notion: {e}") from e
        finally:
            s.client.close()


# --- Operacions -------------------------------------------------------------------------------

def parse_id(value: str) -> str | None:
    """Extreu l'identificador d'un enllaç de Notion (o d'un identificador sol)."""
    value = (value or "").strip().split("?")[0].split("#")[0]
    m = re.search(r"([0-9a-fA-F]{8}-?[0-9a-fA-F]{4}-?[0-9a-fA-F]{4}-?[0-9a-fA-F]{4}-?[0-9a-fA-F]{12})$", value)
    if not m:
        return None
    h = m.group(1).replace("-", "").lower()
    return f"{h[:8]}-{h[8:12]}-{h[12:16]}-{h[16:20]}-{h[20:]}"


def _json(text: str):
    try:
        return json.loads(text)
    except json.JSONDecodeError:
        m = re.search(r"\{.*\}", text, re.S)
        if m:
            try:
                return json.loads(m.group(0))
            except json.JSONDecodeError:
                pass
    return None


def search_pages(query: str) -> list[dict]:
    def run(s: _Session):
        # La cerca no accepta una consulta buida: llavors es mostren les pàgines recents
        if query.strip():
            text = s.call(s.tool("search"), {"query": query.strip(), "query_type": "internal"})
        else:
            text = s.call(s.tool("list-recent-pages"), {"limit": 50})
        data = _json(text) or {}
        results = data.get("results", []) if isinstance(data, dict) else []
        pages, seen = [], set()
        for r in results:
            pid = parse_id(str(r.get("id", ""))) or parse_id(str(r.get("url", "")))
            if pid and pid not in seen and r.get("type", "page") == "page":
                seen.add(pid)
                pages.append({"id": pid, "title": r.get("title") or "Sense títol",
                              "path": r.get("path", ""), "url": r.get("url", "")})
        return pages

    return _with_session(run, retries=5)


_CHILD = re.compile(r'<page url="([^"]+)"[^>]*>(.*?)</page>', re.S)
_ANCESTOR = re.compile(r'<(?:parent|ancestor-\d+)-page url="([^"]+)" title="([^"]*)"')


def browse(page_id: str) -> dict:
    """Retorna una pàgina amb el camí fins a l'arrel i les seves subpàgines."""
    pid = parse_id(page_id)
    if not pid:
        raise NotionError("Identificador de pàgina no vàlid.")
    data = _json(_with_session(lambda s: s.call(s.tool("fetch"), {"id": pid}), retries=5)) or {}
    text = data.get("text", "")
    head, _, content = text.partition("<content>")
    ancestors = [{"id": parse_id(u), "title": html.unescape(t) or "Sense títol"}
                 for u, t in _ANCESTOR.findall(head) if parse_id(u)]
    children, seen = [], set()
    for url, title in _CHILD.findall(content):
        cid = parse_id(url)
        if cid and cid not in seen:
            seen.add(cid)
            children.append({"id": cid, "title": html.unescape(re.sub(r"<[^>]+>", "", title)).strip() or "Sense títol"})
    return {"id": pid, "title": data.get("title") or "Sense títol", "url": data.get("url", ""),
            "ancestors": ancestors[::-1], "children": children}


def check(settings: dict) -> dict:
    if not connected():
        return {"ok": False, "error": "No hi ha cap compte de Notion connectat."}
    try:
        _with_session(lambda s: None)
    except NotionError as e:
        return {"ok": False, "error": str(e)}
    if not settings.get("notion_parent"):
        return {"ok": True, "message": "Compte connectat ✓ Tria la pàgina on es desaran les transcripcions."}
    return {"ok": True, "message": f"Connectat ✓ Es desarà a «{settings.get('notion_parent_title') or 'la pàgina triada'}»"}


def create_page(settings: dict, title: str, meta: list[str], markdown: str) -> str:
    """Crea una pàgina filla de la destinació configurada i en retorna l'URL."""
    parent = settings.get("notion_parent")
    if not parent:
        raise NotionError("Tria primer la pàgina de Notion on es desaran les transcripcions.")
    content = "\n".join(f"> {m}" for m in meta) + "\n\n" + markdown

    def run(s: _Session):
        text = s.call(s.tool("create-pages"), {
            "parent": {"page_id": parent},
            "pages": [{"properties": {"title": title}, "content": content}],
        })
        data = _json(text)
        if isinstance(data, dict):
            for p in data.get("pages", []):
                if p.get("url"):
                    return p["url"]
        m = re.search(r"https://(?:www\.)?notion\.so/[^\s\"')]+", text)
        return m.group(0) if m else ""

    return _with_session(run)
