"""Estructuració del text transcrit: paràgrafs (local) i formats amb LLM (Salamandra/ALIA...)."""
import httpx

from .export import fmt_time

MODES = {
    "paragrafs": {
        "label": "Text net en paràgrafs",
        "llm": False,
        "description": "Agrupa la transcripció en paràgrafs segons les pauses i els parlants. No necessita LLM.",
    },
    "document": {
        "label": "Document redactat",
        "llm": True,
        "description": "Text polit amb títols i subtítols, sense crosses ni repeticions.",
    },
    "resum": {
        "label": "Resum i punts clau",
        "llm": True,
        "description": "Resum executiu, idees principals i conclusions.",
    },
    "acta": {
        "label": "Acta de reunió",
        "llm": True,
        "description": "Assistents, temes tractats, acords i tasques pendents.",
    },
    "acta_crp": {
        "label": "Acta CRP Osona",
        "llm": True,
        "description": "Acta amb l'estructura i l'estil del CRP Osona (fes-acta): temes, conclusions i properes accions.",
        "input": "Dades de la reunió (opcional): data i hora, lloc, assistents, excusats, propera reunió...",
    },
    "entrevista": {
        "label": "Entrevista (P/R)",
        "llm": True,
        "description": "Format pregunta-resposta.",
    },
    "personalitzat": {
        "label": "Instrucció personalitzada",
        "llm": True,
        "description": "Escriu tu mateix què vols obtenir.",
        "input": "Què vols obtenir? Ex.: Fes una llista de totes les propostes que s'han fet, indicant qui les ha fet.",
    },
}

SYSTEM = (
    "Ets un assistent expert en redacció en català. Treballes amb transcripcions automàtiques "
    "d'àudio, que poden contenir errors de reconeixement, crosses (eh, mmm, doncs...) i repeticions. "
    "Respon sempre en català correcte i en format Markdown. No inventis mai informació que no "
    "aparegui a la transcripció."
)

MAP_PROMPTS = {
    "document": (
        "Reescriu aquest fragment de transcripció com a text ben redactat. Elimina crosses, "
        "falsos inicis i repeticions, corregeix errors evidents de reconeixement i organitza'l en "
        "paràgrafs amb títols (##) i subtítols (###) quan canviï el tema. Conserva tot el contingut "
        "i el sentit original; no resumeixis. Retorna només el text."
    ),
    "resum": (
        "Extreu en forma de llista les idees, dades, noms, xifres i conclusions importants "
        "d'aquest fragment de transcripció. Sigues fidel al text."
    ),
    "acta": (
        "D'aquest fragment de transcripció d'una reunió, extreu en forma de llista: persones "
        "esmentades o que intervenen, temes tractats, acords presos, tasques (amb responsable i "
        "termini si s'esmenten) i dubtes pendents. Sigues fidel al text."
    ),
    "acta_crp": (
        "D'aquest fragment de transcripció d'una reunió, extreu en forma de llista: data, hora i lloc "
        "si s'esmenten; persones que intervenen o s'esmenten (i si algú s'excusa); temes i subtemes "
        "tractats amb un resum breu del que s'hi diu; acords, decisions o punts que queden oberts; "
        "accions a fer (què, qui i quan); i la data de la propera reunió si es fixa. Sigues fidel al text."
    ),
    "entrevista": (
        "Converteix aquest fragment de transcripció d'una entrevista en format pregunta-resposta. "
        "Usa **P:** per a les preguntes i **R:** per a les respostes. Elimina crosses i repeticions "
        "però conserva el contingut complet de les respostes. Retorna només el text."
    ),
}

FINAL_PROMPTS = {
    "resum": (
        "Elabora un resum professional amb aquesta estructura:\n"
        "# Títol descriptiu\n## Resum executiu\n(un o dos paràgrafs)\n## Punts clau\n(llista)\n"
        "## Conclusions\n(llista o paràgraf; si no n'hi ha, indica-ho)"
    ),
    "acta": (
        "Redacta una acta de reunió amb aquesta estructura:\n"
        "# Acta de la reunió\n## Assistents\n## Ordre del dia / temes tractats\n"
        "## Desenvolupament\n(un apartat ### per tema, amb un resum del que s'hi ha dit)\n"
        "## Acords\n## Tasques pendents\n(taula Markdown amb columnes Tasca | Responsable | Termini)\n"
        "Si alguna informació no apareix a la transcripció, escriu «No consta»."
    ),
    # Adaptat de l'habilitat fes-acta (CRP Osona / Servei Educatiu d'Osona)
    "acta_crp": (
        "Redacta l'acta d'aquesta reunió. L'objectiu és que qualsevol persona que no hi era sàpiga en "
        "dos minuts què s'hi va parlar, què es va decidir i qui ha de fer què: és un RESUM, no una "
        "transcripció neta.\n\n"
        "Criteris:\n"
        "- Agrupa les intervencions en 2-6 temes, encara que se'n parlés en moments diferents. Dins de "
        "cada tema, separa subtemes quan hi hagi aspectes diferenciats (un tema senzill pot tenir un sol subtema).\n"
        "- Per a cada subtema, un resum breu de 2-5 frases en prosa, en tercera persona i en passat "
        "(«Es comenta que...», «La Marta explica...»).\n"
        "- Conclusions: acords, decisions, consensos o punts oberts. Si no n'hi ha, escriu "
        "«Sense acords; queda pendent de...». No en forcis cap.\n"
        "- Recull totes les accions (què, qui i quan), surtin d'on surtin.\n"
        "- Català estàndard, registre formal però planer. Elimina crosses, repeticions i digressions.\n"
        "- Corregeix errors evidents de transcripció; si un nom no és clar, marca'l amb [?].\n"
        "- No inventis dades: el que no se sàpiga, escriu [per completar].\n"
        "- Data en format dd/mm/aaaa i hora en format 24 h. Si és en línia, al lloc posa la plataforma.\n\n"
        "Fes servir EXACTAMENT aquesta estructura Markdown (amb les emoticones):\n\n"
        "# Acta de reunió\n"
        "**[Títol descriptiu de la reunió]**\n\n"
        "*Paraules clau: paraula1 · paraula2 · paraula3*\n\n"
        "## ⏰ Informació de la reunió\n"
        "- Data i hora: ...\n- Lloc: ...\n- Assistents: ...\n"
        "(afegeix «- Excusen l'assistència: ...» només si se n'esmenta algú)\n\n"
        "## 📝 Notes de la reunió\n"
        "### Tema 1: [nom del tema]\n"
        "#### Subtema 1: [nom]\n"
        "[Resum del subtema]\n\n"
        "**Conclusions**\n"
        "1. ...\n2. ...\n\n"
        "(repeteix per a cada subtema i tema)\n\n"
        "## 📅 Properes accions\n"
        "| Acció | Responsable | Termini |\n|---|---|---|\n| ... | ... | ... |\n\n"
        "Si no hi ha responsable o termini, posa «—». Si no hi ha cap acció, escriu «No s'han acordat "
        "noves accions.» en lloc de la taula. Si es fixa la propera reunió, afegeix al final "
        "«Propera reunió: ...»."
    ),
}

# Modes en què cada fragment es reescriu i el resultat és la concatenació
REWRITE_MODES = {"document", "entrevista"}


def plain_text(segments: list[dict], timestamps: bool = False) -> str:
    """Text lineal, amb el nom del parlant quan canvia."""
    lines, current = [], None
    for s in segments:
        prefix = f"[{fmt_time(s['start'])}] " if timestamps else ""
        speaker = s.get("speaker") or ""
        if speaker and speaker != current:
            lines.append(f"\n{prefix}{speaker}: {s['text']}")
        else:
            lines.append(f"{prefix}{s['text']}")
        current = speaker or current
    return "\n".join(lines).strip()


def paragraphs(segments: list[dict], pause: float = 1.5, max_chars: int = 900) -> str:
    """Estructura sense LLM: nou paràgraf quan hi ha una pausa llarga, canvia el parlant o és massa llarg."""
    blocks, current, prev = [], None, None
    for s in segments:
        speaker = s.get("speaker") or ""
        new_block = (
            current is None
            or speaker != current["speaker"]
            or (prev and s["start"] - prev["end"] >= pause and len(current["text"]) > 200)
            or len(current["text"]) >= max_chars
        )
        if new_block:
            current = {"speaker": speaker, "start": s["start"], "text": s["text"]}
            blocks.append(current)
        else:
            current["text"] += " " + s["text"]
        prev = s

    out = []
    for b in blocks:
        head = f"*[{fmt_time(b['start'])}]* "
        if b["speaker"]:
            head += f"**{b['speaker']}:** "
        out.append(head + b["text"])
    return "\n\n".join(out)


def chunk_text(text: str, max_chars: int) -> list[str]:
    """Divideix el text per línies/frases sense tallar-les pel mig."""
    chunks, current = [], ""
    for line in text.splitlines(keepends=True):
        if len(current) + len(line) > max_chars and current:
            chunks.append(current)
            current = ""
        current += line
    if current.strip():
        chunks.append(current)
    return chunks


class LLMError(Exception):
    pass


def chat(settings: dict, user_prompt: str) -> str:
    headers = {"Content-Type": "application/json"}
    if settings.get("llm_api_key"):
        headers["Authorization"] = f"Bearer {settings['llm_api_key']}"
    url = settings["llm_base_url"].rstrip("/") + "/chat/completions"
    payload = {
        "model": settings["llm_model"],
        "messages": [
            {"role": "system", "content": SYSTEM},
            {"role": "user", "content": user_prompt},
        ],
        "temperature": settings["llm_temperature"],
        "stream": False,
    }
    try:
        r = httpx.post(url, json=payload, headers=headers, timeout=httpx.Timeout(1800, connect=10))
    except httpx.ConnectError as e:
        raise LLMError(
            f"No es pot connectar amb el servidor de LLM a {settings['llm_base_url']}. "
            "Comprova que Ollama o LM Studio estiguin en marxa."
        ) from e
    except httpx.HTTPError as e:
        raise LLMError(f"Error de comunicació amb el LLM: {e}") from e
    if r.status_code != 200:
        raise LLMError(f"El servidor de LLM ha respost {r.status_code}: {r.text[:400]}")
    return r.json()["choices"][0]["message"]["content"].strip()


def check_llm(settings: dict) -> dict:
    headers = {}
    if settings.get("llm_api_key"):
        headers["Authorization"] = f"Bearer {settings['llm_api_key']}"
    try:
        r = httpx.get(settings["llm_base_url"].rstrip("/") + "/models", headers=headers, timeout=3)
        models = [m.get("id") for m in r.json().get("data", [])] if r.status_code == 200 else []
        return {"ok": r.status_code == 200, "models": models}
    except (httpx.HTTPError, ValueError):
        return {"ok": False, "models": []}


def run_llm(mode: str, segments: list[dict], settings: dict, instruction: str = "",
            on_progress=None) -> str:
    text = plain_text(segments)
    chunks = chunk_text(text, settings["llm_chunk_chars"])
    total_steps = len(chunks) + (0 if mode in REWRITE_MODES or len(chunks) == 1 else 1)

    def step(i):
        if on_progress:
            on_progress(i / total_steps)

    if mode == "personalitzat":
        if not instruction.strip():
            raise LLMError("Cal escriure una instrucció.")
        if len(chunks) == 1:
            step(0)
            return chat(settings, f"{instruction}\n\nTRANSCRIPCIÓ:\n{text}")
        map_prompt = (f"Extreu d'aquest fragment de transcripció tota la informació rellevant per a "
                      f"aquesta tasca: «{instruction}». Respon en forma de notes.")
        final_prompt = instruction
    elif mode in REWRITE_MODES:
        parts = []
        for i, chunk in enumerate(chunks):
            step(i)
            parts.append(chat(settings, f"{MAP_PROMPTS[mode]}\n\nTRANSCRIPCIÓ:\n{chunk}"))
        step(total_steps)
        return "\n\n".join(parts)
    else:
        map_prompt, final_prompt = MAP_PROMPTS[mode], FINAL_PROMPTS[mode]
        if instruction.strip():
            final_prompt += ("\n\nDADES DE LA REUNIÓ FACILITADES PER L'USUARI (tenen prioritat sobre "
                             f"la transcripció):\n{instruction.strip()}")
        if len(chunks) == 1:
            step(0)
            return chat(settings, f"{final_prompt}\n\nTRANSCRIPCIÓ:\n{text}")

    # Transcripcions llargues: notes per fragment (map) i document final (reduce)
    notes = []
    for i, chunk in enumerate(chunks):
        step(i)
        notes.append(chat(settings, f"{map_prompt}\n\nFRAGMENT {i + 1} de {len(chunks)}:\n{chunk}"))
    step(len(chunks))
    joined = "\n\n".join(f"### Notes del fragment {i + 1}\n{n}" for i, n in enumerate(notes))
    return chat(settings, f"{final_prompt}\n\nNOTES EXTRETES DE LA TRANSCRIPCIÓ COMPLETA:\n{joined}")
