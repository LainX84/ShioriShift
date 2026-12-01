# Architecture / Architettura

[English](#english) · [Italiano](#italiano)

<a id="english"></a>
## 🇬🇧 English

### Source tree

```
ShioriShift.pyw     launcher: bootstraps venv + dependencies on first run, then calls app.main.run()
app/
  __init__.py                version (1.0.0), app name, author
  main.py                    Qt bootstrap, logging, theme (system/light/dark), window rebuild on language change
  paths.py                   data folders (root by default, override with SHIORISHIFT_DATA); LLM/ and LLM/_engine
  settings.py                settings (config/settings.json), API keys (config/secrets.json), migration from the prototype
  i18n.py / i18n_en.py       t() translation function; Italian source strings → English dictionary
  epub/
    book.py                  container.xml → OPF → manifest/spine/metadata; writes the new EPUB by copying the zip
    segmenter.py             XHTML/NCX → translation segments with <tN>/<xN/> tags; tolerant rebuild
  engine/
    translator.py            TranslationJob: batching, validation, retries, fallbacks, report, resume, title
    translation_models.py    prompt formats: chat (batches) or TranslateGemma (official single-message prompt)
    corrections.py           …_report.json, manual corrections applied to the translated EPUB and to the memory
    prompts.py               system/user prompts, review prompt, <seg id="N"> parser
    glossary.py              whole-word glossary, priority book > series > global > story terms; compliance check
    typography.py            quotes/ellipses/apostrophes/dashes normalized to the original's dominant style
    credits.py               translation credit line (copyright page) and OPF dc:contributor
    story_context.py         narrator, characters, terms; LLM analysis with heuristic fallback
    web_context.py           optional online lookup (AniList, Wikipedia, Fandom), filtered on the book, cached
    memory.py                SQLite translation memory (cache/translation_memory_v2.db)
    languages.py             supported languages (ISO code, English name for prompts, UI label)
  llm/
    base.py                  LLMClient interface, GenParams, errors, reasoning-tag cleanup
    remote.py                OpenAI-compatible streaming client, native Ollama client, Anthropic client, cloud presets
    builtin.py               managed llama-server process (port, --fit, --n-cpu-moe, flash attention, KV cache)
    factory.py               builds the client from EngineSettings
  models/
    hardware.py              GPU/VRAM (nvidia-smi, Windows registry, sysfs), RAM, CPU
    catalog.py               curated GGUF catalog + fit/speed estimation (dense vs MoE)
    benchmark.py             measured speeds (llama-server timings or streaming) in config/benchmarks.json
    hub.py                   Hugging Face search, variant grouping (split files), resumable download, import
    runtime.py               picks and installs the right llama.cpp release asset (CUDA/Vulkan/Metal/CPU)
  gui/                       PySide6 UI: one module per page, shared AppState, theme (QSS), runtime-drawn icon
  resources/                 icon.png / icon.ico
  tests/                     pytest suite with a fake LLM and a fake OpenAI-compatible server
tools/screenshots.py         regenerates docs/screenshots with demo data (no model needed)
.github/                     CI tests, release builds (Windows, Linux, macOS Intel/Apple Silicon), issue/PR templates
```

### Translation flow

1. `EpubBook.open` reads `META-INF/container.xml`, the OPF manifest and the spine.
2. `XhtmlDocument` extracts leaf blocks (`p`, `h1-h6`, `li`, `td`, …). Inline formatting becomes `<t1>…</t1>`,
   empty elements (`br`, `img`, anchors) become `<x2/>`; a tag wrapping the whole block is removed from the prompt.
3. Segments already in the translation memory are applied immediately; the others are grouped into batches sized
   from the model context and the quality preset.
4. Each batch prompt contains only the glossary terms and characters that appear in it, plus the last translated lines.
5. Every output segment is validated (tags, omissions, untranslated text). On failure: split the batch, retry the
   single segment, then fall back (lenient tag rebuild or original text). Problems go to the report, never stop the job.
   A valid segment that does not follow the locked glossary terms is retried with the terms highlighted; if it still
   fails, the best version is kept and reported. Memory keys include a fingerprint of the glossary terms in the segment.
   Before being written, every translation is normalized to the original's typographic style.
6. Modified documents are serialized and the new EPUB is written by copying the original archive entry by entry
   (mimetype first, uncompressed) with the language updated in OPF and XHTML. Optionally a translation credit is
   added after the original translator's line on the copyright page, plus a `dc:contributor` (role `trl`) in the OPF.

### Built-in engine

`BuiltinLlamaClient` starts `llama-server` from `LLM/_engine/llama.cpp/<tag>/` on a free local port with
`--fit` (automatic memory fitting) unless the user forces `-ngl` / `--n-cpu-moe`. Hybrid "thinking" models get
`enable_thinking: false`; reasoning models (gpt-oss) get `reasoning_effort: low`. The process is stopped on exit
(also via `atexit`) so it never keeps VRAM busy.

### UI

`AppState` (a `QObject`) holds settings, the open book, glossaries, story context and the LLM client, and emits
signals to the pages. Long operations run in `QThreadPool` tasks (`widgets.run_task`). Changing the UI language
rebuilds the main window; the theme follows the OS when set to *System* (`QStyleHints.colorScheme`).

---

<a id="italiano"></a>
## 🇮🇹 Italiano

### Struttura del codice

```
ShioriShift.pyw     avvio: al primo lancio crea il venv e installa le dipendenze, poi chiama app.main.run()
app/
  __init__.py                versione (1.0.0), nome, autore
  main.py                    avvio Qt, logging, tema (sistema/chiaro/scuro), ricostruzione finestra al cambio lingua
  paths.py                   cartelle dati (radice del programma, override con SHIORISHIFT_DATA); LLM/ e LLM/_engine
  settings.py                impostazioni (config/settings.json), chiavi API (config/secrets.json), migrazione dal prototipo
  i18n.py / i18n_en.py       funzione t(); stringhe sorgente in italiano → dizionario inglese
  epub/
    book.py                  container.xml → OPF → manifest/spine/metadati; scrive il nuovo EPUB copiando lo zip
    segmenter.py             XHTML/NCX → segmenti con tag <tN>/<xN/>; ricostruzione tollerante
  engine/
    translator.py            TranslationJob: lotti, validazione, nuovi tentativi, ripieghi, report, ripresa, titolo
    translation_models.py    formati di prompt: chat (lotti) o TranslateGemma (prompt ufficiale a messaggio singolo)
    corrections.py           …_report.json, correzioni manuali applicate all'EPUB tradotto e alla memoria
    prompts.py               prompt di sistema/utente, prompt di revisione, parser <seg id="N">
    glossary.py              glossario a parole intere, priorità libro > serie > globale > termini della storia; controllo
    typography.py            virgolette/puntini/apostrofi/trattini uniformati allo stile dominante dell'originale
    credits.py               riga di credito della traduzione (pagina del copyright) e dc:contributor nell'OPF
    story_context.py         narratore, personaggi, termini; analisi con LLM e ripiego euristico
    web_context.py           ricerca online facoltativa (AniList, Wikipedia, Fandom), filtrata sul libro, in cache
    memory.py                memoria di traduzione SQLite (cache/translation_memory_v2.db)
    languages.py             lingue supportate (codice ISO, nome inglese per i prompt, etichetta UI)
  llm/
    base.py                  interfaccia LLMClient, GenParams, errori, pulizia dei tag di ragionamento
    remote.py                client OpenAI-compatibile in streaming, Ollama nativo, Anthropic, preset cloud
    builtin.py               processo llama-server gestito (porta, --fit, --n-cpu-moe, flash attention, cache KV)
    factory.py               crea il client dalle EngineSettings
  models/
    hardware.py              GPU/VRAM (nvidia-smi, registro di Windows, sysfs), RAM, CPU
    catalog.py               catalogo GGUF + stima di compatibilità/velocità (denso vs MoE)
    benchmark.py             velocità misurate (tempi di llama-server o streaming) in config/benchmarks.json
    hub.py                   ricerca Hugging Face, varianti (file divisi), download riprendibile, importazione
    runtime.py               sceglie e installa la release giusta di llama.cpp (CUDA/Vulkan/Metal/CPU)
  gui/                       interfaccia PySide6: un modulo per pagina, AppState condiviso, tema (QSS), icona disegnata
  resources/                 icon.png / icon.ico
  tests/                     test pytest con LLM finto e server OpenAI-compatibile finto
tools/screenshots.py         rigenera docs/screenshots con dati dimostrativi (nessun modello necessario)
.github/                     test automatici, build delle release (Windows, Linux, macOS Intel/Apple Silicon), modelli issue/PR
```

### Flusso di traduzione

1. `EpubBook.open` legge `META-INF/container.xml`, il manifest OPF e lo spine.
2. `XhtmlDocument` estrae i blocchi foglia (`p`, `h1-h6`, `li`, `td`, …). La formattazione inline diventa
   `<t1>…</t1>`, gli elementi vuoti (`br`, `img`, ancore) diventano `<x2/>`; un tag che avvolge tutto il blocco
   viene tolto dal prompt.
3. I segmenti già presenti in memoria vengono applicati subito; gli altri sono raggruppati in lotti dimensionati in base
   al contesto del modello e al profilo di qualità.
4. Ogni prompt contiene solo i termini del glossario e i personaggi presenti nel lotto, più le ultime righe tradotte.
5. Ogni segmento viene validato (tag, omissioni, testo non tradotto). In caso di errore: divisione del lotto, nuovo
   tentativo sul singolo segmento, poi ripiego (ricostruzione tollerante dei tag o testo originale). I problemi finiscono
   nel report, non fermano mai il lavoro. Un segmento valido che non rispetta i termini bloccati del glossario viene
   ritradotto con i termini evidenziati; se non basta si tiene la versione migliore e la si segnala. Le chiavi della
   memoria includono un'impronta dei termini del glossario presenti nel segmento. Prima della scrittura ogni traduzione
   viene uniformata allo stile tipografico dell'originale.
6. I documenti modificati vengono serializzati e il nuovo EPUB viene scritto copiando l'archivio originale voce per voce
   (mimetype per primo, non compresso) con la lingua aggiornata in OPF e XHTML. Se attivo, viene aggiunto il credito
   della traduzione dopo la riga del traduttore originale nella pagina del copyright, più un `dc:contributor`
   (ruolo `trl`) nell'OPF.

### Motore integrato

`BuiltinLlamaClient` avvia `llama-server` da `LLM/_engine/llama.cpp/<tag>/` su una porta locale libera con `--fit`
(adattamento automatico alla memoria) a meno che l'utente non imponga `-ngl` / `--n-cpu-moe`. Ai modelli con
"thinking" ibrido viene passato `enable_thinking: false`; ai modelli di ragionamento (gpt-oss) `reasoning_effort: low`.
Il processo viene chiuso all'uscita (anche tramite `atexit`) per non lasciare la VRAM occupata.

### Interfaccia

`AppState` (un `QObject`) contiene impostazioni, libro aperto, glossari, contesto e client LLM, ed emette segnali verso
le pagine. Le operazioni lunghe girano in task del `QThreadPool` (`widgets.run_task`). Il cambio di lingua ricostruisce
la finestra principale; il tema segue il sistema operativo quando è impostato su *Sistema* (`QStyleHints.colorScheme`).
