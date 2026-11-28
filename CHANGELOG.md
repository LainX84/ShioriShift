# Changelog

[English](#english) · [Italiano](#italiano)

<a id="english"></a>
## 🇬🇧 English

### 1.0.0 — 2026-11-26

First public release, rewritten from scratch by **LainX84** starting from an earlier private prototype.

**Added**
- Built-in llama.cpp engine with automatic download of the right build (CUDA, Vulkan, Metal, CPU).
- MoE support with expert offloading to system RAM (`--n-cpu-moe`, automatic `--fit`).
- Hardware detection and a catalog of recommended models with fit and speed estimates.
- Model download from Hugging Face (split files, resumable), Hugging Face search, `.gguf` import with recognition;
  everything stored in the `LLM/` folder.
- Engines: Ollama (native API with context size), LM Studio, OpenAI-compatible servers, cloud APIs
  (OpenAI, Gemini, Anthropic, DeepSeek, Mistral, OpenRouter, Groq).
- New translation pipeline: batched numbered segments, short inline tags, validation, targeted retries,
  automatic fixes and a final report; translation memory for instant resume.
- Story context (narrator, genders, aliases, terms, style notes) with automatic analysis; global and per-book glossary.
- Quality presets (Fast / Balanced / Best quality), optional review pass, custom instructions, NCX translation.
- New interface: sidebar, drag & drop, live preview, Italian/English UI, system/light/dark theme.
- Single launcher `ShioriShift.pyw` that sets up the virtual environment on first run.
- Demo book (public domain) and bilingual documentation with screenshots.
- Side-by-side editor to fix the segments listed in the report (*Fix segments* at the end of a translation, or
  *Fix a translated book…*): original and translation next to each other, tag check, retranslation of a single
  segment, "keep the original". Corrections are written straight into the translated EPUB and stored in the
  translation memory as manual, so a new translation of the book (even with another model) reuses them.
  A machine-readable `…_report.json` is saved next to the `…_report.txt`.
- Book queue: several EPUBs translated one after another with the same options, each with its own story context
  and glossary; a broken file is skipped, an engine error stops the queue.
- Optional translation of the book title in the metadata (`dc:title` in the OPF and the NCX `docTitle`).
- Translation-specific models: TranslateGemma 4B/12B in the catalog and their official prompt format (one user
  message, no system prompt, one segment per request), detected from the model name or chosen in *Engine*.
- Measured speed per model: *Measure speed* (Engine page and local models list) reads the exact llama-server
  timings, or measures streaming for other engines; the real speed of every finished translation is saved too.
  Measured values replace the estimates in the *Models* page (`config/benchmarks.json`).
- Choice of the output folder for translated files (next to the original or a folder of your choice).
- When starting the built-in engine for the first time in a session, ShioriShift asks whether to use the last model.
- Paths in `settings.json` are stored relative to the program folder, so the folder can be renamed or moved.
- Ready-made executables for Windows, Linux, macOS Intel and macOS Apple Silicon, built by GitHub Actions for every
  release; automated tests on all three systems.
- Released under the GNU General Public License v3.0.
- DRM-protected EPUBs (Adobe ADEPT, Apple FairPlay, Readium LCP, …) are recognised and refused: ShioriShift does
  not remove or bypass DRM. Standard font obfuscation is still supported. Disclaimer added to README.

**Fixed compared to the prototype**
- `[[EM_START]]`-style placeholders lost by models → short `<t1>` tags + tolerant rebuild.
- One failing segment aborting the whole book → retries, fallbacks and report.
- False positives of the "fused words" validator (e.g. *opera*, *Diritti*) → removed.
- Huge, repetitive prompts (duplicated relationships, wrong aliases) → compact context with only relevant characters.
- Glossary forcing capital letters and leaving `TERM_` placeholders → glossary as prompt guidance.
- Ollama silently truncating prompts → native API with `num_ctx`.
- LM Studio "400 Bad Request" without details → server error message shown.
- EPUB rewritten by ebooklib → original archive copied entry by entry.

---

<a id="italiano"></a>
## 🇮🇹 Italiano

### 1.0.0 — 2026-11-26

Prima versione pubblica, riscritta da zero da **LainX84** partendo da un prototipo privato precedente.

**Aggiunto**
- Motore llama.cpp integrato con download automatico della build giusta (CUDA, Vulkan, Metal, CPU).
- Supporto MoE con offload degli esperti nella RAM di sistema (`--n-cpu-moe`, `--fit` automatico).
- Rilevamento hardware e catalogo di modelli consigliati con stima di compatibilità e velocità.
- Download dei modelli da Hugging Face (file divisi, ripresa), ricerca su Hugging Face, importazione di `.gguf` con
  riconoscimento; tutto salvato nella cartella `LLM/`.
- Motori: Ollama (API nativa con dimensione del contesto), LM Studio, server OpenAI-compatibili, API cloud
  (OpenAI, Gemini, Anthropic, DeepSeek, Mistral, OpenRouter, Groq).
- Nuova pipeline di traduzione: segmenti numerati a lotti, tag inline brevi, validazione, nuovi tentativi mirati,
  correzioni automatiche e report finale; memoria di traduzione per la ripresa immediata.
- Contesto della storia (narratore, generi, alias, termini, note di stile) con analisi automatica; glossario globale e per libro.
- Profili di qualità (Veloce / Bilanciata / Qualità massima), revisione facoltativa, istruzioni personali, traduzione dell'NCX.
- Nuova interfaccia: barra laterale, trascinamento dei file, anteprima live, interfaccia italiano/inglese, tema sistema/chiaro/scuro.
- Un solo file di avvio `ShioriShift.pyw` che prepara l'ambiente virtuale al primo lancio.
- Libro dimostrativo (pubblico dominio) e documentazione bilingue con screenshot.
- Editor affiancato per correggere i segmenti del report (*Correggi segmenti* a fine traduzione, oppure
  *Correggi un libro tradotto…*): originale e traduzione uno accanto all'altro, controllo dei tag, nuova traduzione del
  singolo segmento, «lascia l'originale». Le correzioni vengono scritte direttamente nell'EPUB tradotto e salvate nella
  memoria di traduzione come manuali: una nuova traduzione del libro (anche con un altro modello) le riusa.
  Accanto a `…_report.txt` viene salvato anche `…_report.json`.
- Coda di libri: più EPUB tradotti uno dopo l'altro con le stesse opzioni, ognuno con il proprio contesto della
  storia e glossario; un file rovinato viene saltato, un errore del motore ferma la coda.
- Traduzione facoltativa del titolo nei metadati (`dc:title` nell'OPF e `docTitle` dell'NCX).
- Modelli specifici per la traduzione: TranslateGemma 4B/12B nel catalogo e il loro formato di prompt ufficiale (un
  solo messaggio utente, niente prompt di sistema, un segmento per richiesta), riconosciuto dal nome del modello o
  scelto in *Motore*.
- Velocità misurata per modello: *Misura velocità* (pagina Motore ed elenco dei modelli sul computer) legge i tempi
  esatti di llama-server, o misura lo streaming con gli altri motori; viene salvata anche la velocità reale di ogni
  traduzione completata. I valori misurati sostituiscono le stime nella pagina *Modelli* (`config/benchmarks.json`).
- Scelta della cartella per i file tradotti (accanto all'originale o in una cartella a scelta).
- Al primo avvio del motore integrato in una sessione, ShioriShift chiede se usare l'ultimo modello.
- I percorsi in `settings.json` sono salvati relativi alla cartella del programma, che si può quindi rinominare o spostare.
- Eseguibili pronti per Windows, Linux, macOS Intel e macOS Apple Silicon, creati da GitHub Actions a ogni release;
  test automatici sui tre sistemi.
- Distribuito con la GNU General Public License v3.0.
- Gli EPUB protetti da DRM (Adobe ADEPT, Apple FairPlay, Readium LCP, …) vengono riconosciuti e rifiutati: ShioriShift
  non rimuove né aggira i DRM. L'offuscamento standard dei font resta supportato. Avvertenze legali aggiunte al README.

**Corretto rispetto al prototipo**
- Segnaposto tipo `[[EM_START]]` persi dai modelli → tag brevi `<t1>` + ricostruzione tollerante.
- Un singolo segmento sbagliato interrompeva tutto il libro → nuovi tentativi, ripieghi e report.
- Falsi positivi del validatore delle "parole fuse" (es. *opera*, *Diritti*) → rimosso.
- Prompt enormi e ripetitivi (relazioni duplicate, alias sbagliati) → contesto compatto con i soli personaggi rilevanti.
- Glossario che forzava le maiuscole e lasciava segnaposto `TERM_` → glossario come guida nel prompt.
- Ollama troncava i prompt senza avvisare → API nativa con `num_ctx`.
- "400 Bad Request" di LM Studio senza spiegazioni → viene mostrato il messaggio del server.
- EPUB riscritto da ebooklib → archivio originale copiato voce per voce.

