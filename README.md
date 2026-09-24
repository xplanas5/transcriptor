# Transcriptor català

Aplicació web local per transcriure àudio i vídeo en català amb els models de parla del
[projecte Aina (BSC)](https://langtech-bsc.gitbook.io/aina-kit/models/models-de-parla) i
convertir la transcripció en textos estructurats (document, resum, acta, entrevista...)
amb models de llenguatge com Salamandra.

Tot s'executa a l'ordinador: els àudios no s'envien a cap servei extern.

## Funcionalitats

- **Transcripció completa** amb `BSC-LT/faster-whisper-large-v3-ca-punctuated-3370h`
  (Whisper large-v3 ajustat amb 3.370 h de català, amb puntuació i majúscules).
  Accepta MP3, WAV, M4A, OGG, FLAC, MP4, WEBM...
- **Filtre de silencis (VAD)** i marques de temps per segment i per paraula.
- **Vocabulari i context**: noms propis i termes que ajuden el model a escriure'ls bé.
- **Editor**: reproducció sincronitzada, clic a la marca de temps per escoltar el fragment,
  correcció del text, assignació de parlants i marcatge dels fragments dubtosos.
- **Text estructurat**:
  - *Text net en paràgrafs*: local i instantani, sense LLM.
  - *Acta CRP Osona*: estructura i estil de l'habilitat **fes-acta** (paraules clau,
    informació de la reunió, temes i subtemes amb conclusions, taula de properes accions).
    S'exporta a Word amb el logotip i l'estil del CRP Osona. Per tenir-lo a Google Docs,
    puja el .docx a Drive i obre'l amb Documents de Google.
  - *Document redactat*, *Resum i punts clau*, *Acta de reunió*, *Entrevista (P/R)*
    i *Instrucció personalitzada*: fan servir un LLM. Les transcripcions llargues es
    processen per fragments.
- **Exportació**: Word (.docx), TXT, Markdown, subtítols SRT i VTT, i JSON amb temps per paraula.
- Cua de treballs persistent: si es tanca l'aplicació, els treballs pendents es reprenen.

## Executable (.exe)

La carpeta `dist\Transcriptor` conté `Transcriptor.exe`, que no necessita Python.
Es pot copiar sencera (250 MB) a qualsevol ordinador amb Windows de 64 bits.
- La primera transcripció descarrega el model (uns 3 GB, cal connexió a internet).
- Les transcripcions es desen a `dades\`, al costat de l'executable.
- Per tornar-lo a construir després de canviar el codi: `construir_exe.bat`.

## Instal·lació des del codi (Windows)

1. Instal·la Python 3.12 (https://www.python.org) si no el tens.
2. Executa `instalar.bat`. Crea l'entorn i descarrega el model (uns 3 GB).
3. Executa `Engega el transcriptor.bat`. S'obre el navegador a http://127.0.0.1:8765

### Model de llenguatge (opcional, per als formats amb LLM)

1. Instal·la [Ollama](https://ollama.com).
2. Descarrega Salamandra 7B Instruct (BSC):
   ```
   ollama pull hf.co/mradermacher/salamandra-7b-instruct-2606-GGUF:Q4_K_M
   ```
3. A **Configuració**, comprova la connexió. Pots fer servir qualsevol altre servidor
   compatible amb l'API d'OpenAI (LM Studio, vLLM, un servidor del centre...) canviant
   l'URL, el model i la clau.

## Rendiment

Mesurat en un portàtil Intel Core i3-1215U amb 8 GB de RAM i sense GPU:
- Càrrega del model: uns 90 s, només a la primera transcripció de cada sessió.
- Transcripció: uns 1,8 × la durada de l'àudio. Una hora d'àudio triga unes dues hores.
  Canviar l'amplada de feix gairebé no hi afecta.

Amb una GPU NVIDIA i CUDA, el dispositiu automàtic fa servir la GPU (float16) i
és moltes vegades més ràpid. Es poden posar diversos fitxers a la cua i deixar-los
processant.

Amb 8 GB de RAM, és millor no tenir el LLM i una transcripció en marxa alhora.

## Estructura

```
app/
  main.py       API (FastAPI)
  jobs.py       cua i persistència dels treballs
  asr.py        transcripció amb faster-whisper
  structure.py  paràgrafs i formats amb LLM
  export.py     TXT, SRT, VTT, JSON, DOCX
  static/       interfície web
dades/          transcripcions, àudios i configuració (es crea automàticament)
```

## Limitacions

- La separació automàtica de parlants (diarització) no està inclosa. Els parlants
  s'assignen a mà a l'editor, i el nom es propaga als fragments següents.
- Els textos generats per un LLM s'han de revisar abans de fer-los servir.
