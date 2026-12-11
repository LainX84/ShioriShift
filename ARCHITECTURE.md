# Architecture / Architettura

[English](#english) · [Italiano](#italiano)

<a id="english"></a>
## 🇬🇧 English

### Source tree

```
ShioriShift.pyw     launcher: bootstraps venv + dependencies on first run, then calls app.main.run()
app/
  __init__.py                version (1.2.0), app name, author
  main.py                    Qt bootstrap, logging, theme (system/light/dark), window rebuild on language change
  paths.py                   data folders (root by default; %LOCALAPPDATA% etc. for installed/read-only builds; override with SHIORISHIFT_DATA); LLM/ and LLM/_engine
  settings.py                settings (config/settings.json), API keys (config/secrets.json), migration from the prototype
  i18n.py / i18n_en.py       t() translation function; Italian source strings → English dictionary
  updates.py                 update check: GitHub Releases, SemVer comparison, package for this OS (no auto-install)
  session.py                 (1.2.0) SessionState/SessionStore: running translation in config/session.json, atomic, "interrupted" on restart
  system_actions.py          (1.2.0) end-of-job actions: shutdown/sleep commands for Windows, Linux, macOS (none/close handled by the GUI)
  epub/
    book.py                  container.xml → OPF → manifest/spine/metadata; book key (file name + fingerprint); writes the new EPUB by copying the zip
    segmenter.py             XHTML/NCX → translation segments with <tN>/<xN/> tags; encoding detection, markup repair, tolerant rebuild
    reader.py                (1.2.0) EpubReader: chapters in spine order and safe simple HTML for QTextBrowser (no Qt dependency)
  engine/
    translator.py            TranslationJob: batching, validation, retries, fallbacks, report, resume, title; suspension, JobStats
    preview.py               (1.2.0) partial preview EPUB from the translation memory (<name>_anteprima.epub), never calls the model
    translation_models.py    prompt formats: chat (batches) or TranslateGemma (official single-message prompt)
    corrections.py           …_report.json, manual corrections applied to the translated EPUB and to the memory
    prompts.py               system/user prompts, review prompt, <seg id="N"> parser
    glossary.py              whole-word glossary (optional match case), priority book > series > global > story terms; compliance check
    typography.py            quotes/ellipses/apostrophes/dashes normalized to the original's dominant style
    spelling.py              spell check on a word list (resources/wordlists, from wordfreq) + Italian morphology,
                             light rules for en/fr/es/pt/de/nl (endings, prefixes, compounds, irregular verbs)
    epubcheck.py             optional epubcheck validation of the written EPUB; only errors the original lacks
    review_export.py         side-by-side review (HTML/CSV) of two EPUBs with the automatic checks
    credits.py               translation credit line (copyright page) and OPF dc:contributor
    story_context.py         narrator, characters, terms; chapter narrator from POV headers; LLM analysis with heuristic fallback
    web_context.py           optional online lookup (AniList, Wikipedia, Fandom), filtered on the book, cached
    memory.py                SQLite translation memory (cache/translation_memory_v2.db)
    languages.py             supported languages (ISO code, English name for prompts, UI label)
  llm/
    base.py                  LLMClient interface, GenParams, errors (truncated/fatal/auth), shared retry helper, reasoning-tag cleanup
    prompt_format.py         chat vs TranslateGemma prompt format detection
    remote.py                OpenAI-compatible streaming client, native Ollama client, Anthropic client, cloud presets
    builtin.py               managed llama-server process (port, --fit, --n-cpu-moe, flash attention, KV cache)
    factory.py               builds the client from EngineSettings
  models/
    hardware.py              GPU/VRAM (nvidia-smi, Windows registry, sysfs), RAM, CPU
    catalog.py               curated GGUF catalog + fit/speed estimation (dense vs MoE)
    benchmark.py             measured speeds (llama-server timings or streaming) in config/benchmarks.json
    hub.py                   Hugging Face search, variant grouping (split files), resumable download, import
    runtime.py               picks and installs the right llama.cpp release asset (CUDA/Vulkan/Metal/CPU); llama.cpp/Ollama update check
    monitor.py               (1.2.0) SystemMonitor: CPU, RAM, GPU/VRAM, temperatures, llama-server process (psutil, nvidia-smi, sysfs, WMI)
    model_updates.py         (1.2.0) GGUF update check against Hugging Face (size/SHA-256), download registry, Ollama model digests
  gui/                       PySide6 UI: one module per page, shared AppState, theme (QSS), runtime-drawn icon
    page_monitor.py          (1.2.0) Monitor page: translation statistics and system status with charts
    reader_dialog.py         (1.2.0) built-in reader for the preview of the translated part
    end_action.py            (1.2.0) action at the end (none/quit/shut down/sleep) with a cancellable countdown
  resources/                 icon.png / icon.ico
  tests/                     pytest suite with a fake LLM and a fake OpenAI-compatible server
tools/screenshots.py         regenerates docs/screenshots with demo data (no model needed)
tools/release_notes.py       release notes for a version from CHANGELOG.md (used by the release workflow)
installer/ShioriShift.iss    Windows installer (Inno Setup 6): writes installed.ini, so data goes to %LOCALAPPDATA%\ShioriShift
.github/                     CI tests, release builds (Windows, Linux, macOS Intel/Apple Silicon), issue/PR templates
```

### Translation flow

1. `EpubBook.open` reads `META-INF/container.xml`, the OPF manifest and the spine.
2. `XhtmlDocument` extracts leaf blocks (`p`, `h1-h6`, `li`, `td`, …). Inline formatting becomes `<t1>…</t1>`,
   empty elements (`br`, `img`, anchors) become `<x2/>`; a tag wrapping the whole block is removed from the prompt.
   Documents are decoded from their declared encoding and written as UTF-8; malformed markup is repaired (and reported)
   before parsing. For `<ruby>` only the base text goes to the model; the readings are dropped in the translation.
3. Batches are built one at a time while walking through the chapter: segments already in the translation memory
   (manual corrections first) are applied as they are met, the others are grouped into a batch sized from the model
   context and the quality preset. Since the memory is read batch by batch, a segment identical to one translated a
   moment earlier reuses that text, and a resumed job makes the same choices as an uninterrupted one.
4. Each batch prompt contains only the glossary terms and characters that appear in it, the narrator of that part
   of the chapter (after a point-of-view header such as `—Miyuki’s Perspective—`; a batch never spans two narrators),
   plus the three paragraphs that
   precede the batch in the chapter (taken from what is already translated, so the context depends only on the
   position, not on the order in which segments were accepted).
5. Every output segment is validated (tags, omissions, untranslated text). On failure: split the batch, retry the
   single segment, then fall back (lenient tag rebuild or original text). Problems go to the report, never stop the job.
   A valid segment that does not follow the locked glossary terms is retried with the terms highlighted; if it still
   fails, the best version is kept and reported. Truncated answers are never accepted; invalid API keys or missing
   models (401/403/404) and five identical consecutive errors stop the job without writing the EPUB. Memory keys include a fingerprint of the glossary terms in the segment.
   Before being written, every translation is normalized to the original's typographic style.
   When the book is done, the spell check looks for non-existent words (words repeated throughout the book are
   intentional terms and are ignored); with the targeted review the flagged segments go back to the model one by one
   with the suspicious words, otherwise they are only listed in the report. The outcome of each targeted review is
   stored in the memory as a service row (model `marker`, not counted as a translation): after a resume reviewed
   segments are not sent again and the frequent words are computed on the original drafts.
6. Modified documents are serialized and the new EPUB is written by copying the original archive entry by entry
   (mimetype first, uncompressed) with the language updated in OPF and XHTML. Optionally a translation credit is
   added after the original translator's line on the copyright page, plus a `dc:contributor` (role `trl`) in the OPF.

**Pause, suspension and resume (1.2.0).** `_wait_if_paused` is the checkpoint for cancel, pause and suspension. A
suspension (`TranslationJob.request_suspend()`, used by the time limit) is honoured only at a
batch boundary (or between two targeted reviews), even if the job is paused: the batch in progress always finishes and
every validated segment is already in the memory. The job then returns `JobResult(suspended=True, completed=False)`
without writing the EPUB; if the suspension arrives on the last batch the job may simply complete. `active_seconds`
counts working time without pauses (used for the time limit and the ETA) and `stats()` returns a `JobStats` snapshot
that the Monitor page reads from another thread without locks. The GUI records the job in `config/session.json`
(`SessionStore`): a session found as *running* or *paused* at startup is reported as *interrupted* and can be resumed.
Restarting the job simply runs it again on the same memory.

**Preview of the translated part (1.2.0).** `build_partial_preview` creates a `TranslationJob` without a client on its
own copy of the book, applies only what is in the memory (`apply_memory`, same keys, validation and typography as
the real job) and writes `<name>_anteprima.epub` next to the output; the rest stays in the original language.
It can run while the job is translating the same book (the memory has its own lock). `EpubReader` then turns each
chapter into simple HTML for the built-in reader.

### Built-in engine

`BuiltinLlamaClient` starts `llama-server` from `LLM/_engine/llama.cpp/<tag>/` on a free local port with
`--fit` (automatic memory fitting) unless the user forces `-ngl` / `--n-cpu-moe`. Hybrid "thinking" models get
`enable_thinking: false`; reasoning models (gpt-oss) get `reasoning_effort: low`. The process is stopped on exit
(also via `atexit`) so it never keeps VRAM busy. Its `pid` property lets the Monitor follow the `llama-server`
process. Before a model or llama.cpp update, and before shutting down or sleeping the computer, the engine is stopped
(on Windows a GGUF open in `llama-server` cannot be replaced).

### UI

`AppState` (a `QObject`) holds settings, the open book, glossaries, story context and the LLM client, and emits
signals to the pages. Long operations run in `QThreadPool` tasks (`widgets.run_task`). Changing the UI language
rebuilds the main window; the theme follows the OS when set to *System* (`QStyleHints.colorScheme`).
`AppState.current_job` and the `job_changed` signal tell the Monitor page which `TranslationJob` is running;
`SystemMonitor.sample()` can block for up to about 3 seconds, so it always runs in a background task.

---

<a id="italiano"></a>
## 🇮🇹 Italiano

### Struttura del codice

```
ShioriShift.pyw     avvio: al primo lancio crea il venv e installa le dipendenze, poi chiama app.main.run()
app/
  __init__.py                versione (1.2.0), nome, autore
  main.py                    avvio Qt, logging, tema (sistema/chiaro/scuro), ricostruzione finestra al cambio lingua
  paths.py                   cartelle dati (radice del programma; %LOCALAPPDATA% ecc. per versione installata/sola lettura; override con SHIORISHIFT_DATA); LLM/ e LLM/_engine
  settings.py                impostazioni (config/settings.json), chiavi API (config/secrets.json), migrazione dal prototipo
  i18n.py / i18n_en.py       funzione t(); stringhe sorgente in italiano → dizionario inglese
  updates.py                 verifica aggiornamenti: Release GitHub, confronto SemVer, pacchetto per il sistema (niente installazione automatica)
  session.py                 (1.2.0) SessionState/SessionStore: traduzione in corso in config/session.json, scrittura atomica, «interrupted» al riavvio
  system_actions.py          (1.2.0) azioni a fine lavoro: comandi di spegnimento/sospensione per Windows, Linux, macOS (nessuna/chiudi le gestisce la GUI)
  epub/
    book.py                  container.xml → OPF → manifest/spine/metadati; chiave del libro (nome file + impronta); scrive il nuovo EPUB copiando lo zip
    segmenter.py             XHTML/NCX → segmenti con tag <tN>/<xN/>; rilevamento codifica, riparazione markup, ricostruzione tollerante
    reader.py                (1.2.0) EpubReader: capitoli nell'ordine dello spine e HTML semplice e sicuro per QTextBrowser (senza Qt)
  engine/
    translator.py            TranslationJob: lotti, validazione, nuovi tentativi, ripieghi, report, ripresa, titolo; sospensione, JobStats
    preview.py               (1.2.0) EPUB di anteprima parziale dalla memoria di traduzione (<nome>_anteprima.epub), mai il modello
    translation_models.py    formati di prompt: chat (lotti) o TranslateGemma (prompt ufficiale a messaggio singolo)
    corrections.py           …_report.json, correzioni manuali applicate all'EPUB tradotto e alla memoria
    prompts.py               prompt di sistema/utente, prompt di revisione, parser <seg id="N">
    glossary.py              glossario a parole intere (maiuscole esatte facoltative), priorità libro > serie > globale > termini della storia; controllo
    typography.py            virgolette/puntini/apostrofi/trattini uniformati allo stile dominante dell'originale
    spelling.py              controllo ortografico su elenco di parole (resources/wordlists, da wordfreq) + morfologia italiana,
                             regole leggere per en/fr/es/pt/de/nl (desinenze, prefissi, composti, verbi irregolari)
    epubcheck.py             validazione facoltativa dell'EPUB scritto con epubcheck; solo errori assenti nell'originale
    review_export.py         revisione affiancata (HTML/CSV) di due EPUB con i controlli automatici
    credits.py               riga di credito della traduzione (pagina del copyright) e dc:contributor nell'OPF
    story_context.py         narratore, personaggi, termini; narratore del capitolo dalle intestazioni di punto di vista; analisi con LLM e ripiego euristico
    web_context.py           ricerca online facoltativa (AniList, Wikipedia, Fandom), filtrata sul libro, in cache
    memory.py                memoria di traduzione SQLite (cache/translation_memory_v2.db)
    languages.py             lingue supportate (codice ISO, nome inglese per i prompt, etichetta UI)
  llm/
    base.py                  interfaccia LLMClient, GenParams, errori (troncamento/fatali/autenticazione), retry comune, pulizia dei tag di ragionamento
    prompt_format.py         riconoscimento del formato di prompt chat / TranslateGemma
    remote.py                client OpenAI-compatibile in streaming, Ollama nativo, Anthropic, preset cloud
    builtin.py               processo llama-server gestito (porta, --fit, --n-cpu-moe, flash attention, cache KV)
    factory.py               crea il client dalle EngineSettings
  models/
    hardware.py              GPU/VRAM (nvidia-smi, registro di Windows, sysfs), RAM, CPU
    catalog.py               catalogo GGUF + stima di compatibilità/velocità (denso vs MoE)
    benchmark.py             velocità misurate (tempi di llama-server o streaming) in config/benchmarks.json
    hub.py                   ricerca Hugging Face, varianti (file divisi), download riprendibile, importazione
    runtime.py               sceglie e installa la release giusta di llama.cpp (CUDA/Vulkan/Metal/CPU); controllo aggiornamenti llama.cpp/Ollama
    monitor.py               (1.2.0) SystemMonitor: CPU, RAM, GPU/VRAM, temperature, processo llama-server (psutil, nvidia-smi, sysfs, WMI)
    model_updates.py         (1.2.0) controllo aggiornamenti dei GGUF su Hugging Face (dimensione/SHA-256), registro dei download, digest dei modelli Ollama
  gui/                       interfaccia PySide6: un modulo per pagina, AppState condiviso, tema (QSS), icona disegnata
    page_monitor.py          (1.2.0) pagina Monitor: statistiche della traduzione e stato del sistema con grafici
    reader_dialog.py         (1.2.0) lettore integrato per l'anteprima della parte tradotta
    end_action.py            (1.2.0) azione al termine (nessuna/chiudi/spegni/sospendi) con conto alla rovescia annullabile
  resources/                 icon.png / icon.ico
  tests/                     test pytest con LLM finto e server OpenAI-compatibile finto
tools/screenshots.py         rigenera docs/screenshots con dati dimostrativi (nessun modello necessario)
tools/release_notes.py       note di rilascio di una versione da CHANGELOG.md (usato dal workflow di rilascio)
installer/ShioriShift.iss    setup per Windows (Inno Setup 6): scrive installed.ini, così i dati vanno in %LOCALAPPDATA%\ShioriShift
.github/                     test automatici, build delle release (Windows, Linux, macOS Intel/Apple Silicon), modelli issue/PR
```

### Flusso di traduzione

1. `EpubBook.open` legge `META-INF/container.xml`, il manifest OPF e lo spine.
2. `XhtmlDocument` estrae i blocchi foglia (`p`, `h1-h6`, `li`, `td`, …). La formattazione inline diventa
   `<t1>…</t1>`, gli elementi vuoti (`br`, `img`, ancore) diventano `<x2/>`; un tag che avvolge tutto il blocco
   viene tolto dal prompt. I documenti vengono decodificati dalla codifica dichiarata e scritti in UTF-8; il markup
   malformato viene riparato (e segnalato) prima dell'analisi. Per `<ruby>` al modello arriva solo il testo base; le
   letture vengono tolte nella traduzione.
3. I lotti si formano uno alla volta scorrendo il capitolo: i segmenti già presenti in memoria (prima le correzioni
   manuali) vengono applicati man mano che si incontrano, gli altri finiscono in un lotto dimensionato in base al
   contesto del modello e al profilo di qualità. Poiché la memoria si consulta lotto per lotto, un segmento identico a
   uno tradotto poco prima riusa quel testo, e un lavoro ripreso fa le stesse scelte di uno mai interrotto.
4. Ogni prompt contiene solo i termini del glossario e i personaggi presenti nel lotto, il narratore di quella parte
   del capitolo (dopo un'intestazione di punto di vista come `—Miyuki’s Perspective—`; un lotto non attraversa mai due
   narratori), più i tre paragrafi che
   precedono il lotto nel capitolo (presi da ciò che è già tradotto: il contesto dipende solo dalla posizione, non
   dall'ordine in cui i segmenti sono stati accettati).
5. Ogni segmento viene validato (tag, omissioni, testo non tradotto). In caso di errore: divisione del lotto, nuovo
   tentativo sul singolo segmento, poi ripiego (ricostruzione tollerante dei tag o testo originale). I problemi finiscono
   nel report, non fermano mai il lavoro. Un segmento valido che non rispetta i termini bloccati del glossario viene
   ritradotto con i termini evidenziati; se non basta si tiene la versione migliore e la si segnala. Le risposte troncate
   non vengono mai accettate; chiavi API non valide o modelli inesistenti (401/403/404) e cinque errori identici
   consecutivi fermano il lavoro senza scrivere l'EPUB. Le chiavi della
   memoria includono un'impronta dei termini del glossario presenti nel segmento. Prima della scrittura ogni traduzione
   viene uniformata allo stile tipografico dell'originale. A libro finito il controllo ortografico cerca parole
   inesistenti (le parole ripetute in tutto il libro sono termini voluti e vengono ignorate); con la revisione mirata
   i segmenti segnalati tornano al modello uno per uno con le parole sospette, altrimenti finiscono solo nel report.
   L'esito di ogni revisione mirata viene salvato nella memoria come riga di servizio (modello `marker`, non conta come
   traduzione): dopo una ripresa i segmenti già rivisti non vengono richiesti di nuovo e le parole frequenti si
   calcolano sulle bozze originali.
6. I documenti modificati vengono serializzati e il nuovo EPUB viene scritto copiando l'archivio originale voce per voce
   (mimetype per primo, non compresso) con la lingua aggiornata in OPF e XHTML. Se attivo, viene aggiunto il credito
   della traduzione dopo la riga del traduttore originale nella pagina del copyright, più un `dc:contributor`
   (ruolo `trl`) nell'OPF.

**Pausa, sospensione e ripresa (1.2.0).** `_wait_if_paused` è il punto di controllo per annullamento, pausa e
sospensione. Una sospensione (`TranslationJob.request_suspend()`, usata dal limite di tempo)
viene rispettata solo al confine tra due lotti (o tra due revisioni mirate), anche se il job è in pausa: il lotto in
corso finisce sempre e ogni segmento validato è già nella memoria. Il job restituisce allora
`JobResult(suspended=True, completed=False)` senza scrivere l'EPUB; se la sospensione arriva sull'ultimo lotto il job
può semplicemente completarsi. `active_seconds` conta il tempo di lavoro senza le pause (serve al limite di tempo e
alla stima del tempo residuo) e `stats()` restituisce un'istantanea `JobStats` che la pagina Monitor legge da un altro
thread senza lock. La GUI annota il lavoro in `config/session.json` (`SessionStore`): una sessione trovata *running* o
*paused* all'avvio viene restituita come *interrupted* e si può riprendere. Riprendere significa semplicemente
rilanciare il job sulla stessa memoria.

**Anteprima della parte tradotta (1.2.0).** `build_partial_preview` crea un `TranslationJob` senza client su una
propria copia del libro, applica solo ciò che è nella memoria (`apply_memory`, stesse chiavi, validazione e tipografia
del lavoro vero) e scrive `<nome>_anteprima.epub` accanto al file di destinazione; il resto rimane nella lingua
originale. Si può eseguire mentre il job traduce lo stesso libro (la memoria ha il suo lock). `EpubReader` trasforma
poi ogni capitolo in HTML semplice per il lettore integrato.

### Motore integrato

`BuiltinLlamaClient` avvia `llama-server` da `LLM/_engine/llama.cpp/<tag>/` su una porta locale libera con `--fit`
(adattamento automatico alla memoria) a meno che l'utente non imponga `-ngl` / `--n-cpu-moe`. Ai modelli con
"thinking" ibrido viene passato `enable_thinking: false`; ai modelli di ragionamento (gpt-oss) `reasoning_effort: low`.
Il processo viene chiuso all'uscita (anche tramite `atexit`) per non lasciare la VRAM occupata. La proprietà `pid`
permette al Monitor di seguire il processo `llama-server`. Prima di aggiornare un modello o llama.cpp, e prima di
spegnere o sospendere il computer, il motore viene fermato (su Windows un GGUF aperto da `llama-server` non si può
sostituire).

### Interfaccia

`AppState` (un `QObject`) contiene impostazioni, libro aperto, glossari, contesto e client LLM, ed emette segnali verso
le pagine. Le operazioni lunghe girano in task del `QThreadPool` (`widgets.run_task`). Il cambio di lingua ricostruisce
la finestra principale; il tema segue il sistema operativo quando è impostato su *Sistema* (`QStyleHints.colorScheme`).
`AppState.current_job` e il segnale `job_changed` indicano alla pagina Monitor quale `TranslationJob` è in corso;
`SystemMonitor.sample()` può bloccarsi fino a circa 3 secondi, quindi gira sempre in un task in background.
