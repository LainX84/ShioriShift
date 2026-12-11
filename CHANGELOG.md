# Changelog

[English](#english) · [Italiano](#italiano)

<a id="english"></a>
## 🇬🇧 English

### 1.2.0 — 2026-12-11

**Added**
- **Translation session that survives a restart.** The state of the running translation (book, output file, queue,
  time already worked, model and target language) is kept in `config/session.json`. If ShioriShift is closed or the
  computer turns off in the middle of a book, at the next start the *Translate* page offers **Resume**. Everything
  already validated is in the translation memory, so validated work is never lost or translated again *Stop* and closing the window now
  offer to stop at the end of the current batch (nothing is redone) or immediately (only the batch in progress is
  redone).
- **Time limit per session** (option, off by default): after the chosen number of minutes of actual work (pauses do
  not count) the translation is suspended, always at the end of the current batch and never in the middle of it.
  The built-in engine can optionally be stopped at the same time, to free VRAM and RAM. Resuming later follows the same
  steps as a translation that was never interrupted.
- **Read the translated part…** while a book is being translated: ShioriShift writes a preview EPUB
  (`<name>_anteprima.epub`, next to the output file) with the segments already translated, manual corrections
  included, and the original text for the rest, then opens it in a built-in reader (chapters in reading order, titles
  from the table of contents, images, ruby shown as *base (reading)*). The preview never calls the model and uses the
  same memory keys and typography as the real job: what you read is what will end up in the book.
  The preview is deleted when the book is completed.
- **Action at the end**: nothing, quit ShioriShift, shut down or put the computer to sleep when the translation (or
  the whole queue) is finished, after a countdown you can cancel. Everything is saved and the built-in engine is
  stopped first. The action can also run when the time limit is reached.
  For safety, *shut down* and *sleep* are never remembered: they go back to *nothing* after running, after a cancel
  and at every start of the program; while they are active the *Translate* page shows a warning. If other work is
  open (unsaved corrections, a download) the action asks for confirmation first.
- **Monitor page**: translation statistics (segments done and taken from the memory, words, generated tokens, average
  and recent tokens/s, segments per minute, estimated time left, requests, failed requests and retries, active time)
  and system status (CPU, RAM, GPU load, VRAM, temperatures, GPU power, CPU and memory of the `llama-server` process),
  with charts. Sources: psutil, `nvidia-smi`, sysfs/hwmon for AMD GPUs on Linux. Values the system does not
  provide are shown as not available; on macOS some values are missing.
- **Model updates**: ShioriShift checks whether the GGUF models downloaded from Hugging Face have changed in their
  repository (by size, or by SHA-256 on request, which is slower) and can download the new version. The new file is
  written as `.part` and replaces the old one only after it has been verified, so the old model stays usable until
  the end and an interrupted download never leaves a broken GGUF. Downloads are recorded in
  `LLM/.shiorishift_models.json`; models that do not come from Hugging Face (or are not in an `author__name` folder)
  cannot be checked. Ollama models are compared with the official registry: when a newer version exists, ShioriShift
  tells you to run `ollama pull <model>`.
- **Engine updates**: a new llama.cpp release for your build (CUDA, Vulkan, Metal, CPU) is reported and can be
  installed after stopping the engine; for Ollama the installed version is compared with the latest release on GitHub
  and only a notice with the link is shown, because Ollama updates itself with its own installer.
- **Automatic daily check** for model and engine updates (two options in *Settings*, both on by default). Network
  errors during the automatic check are only logged.
- **Collapsible sections** in *Translate*: click the title of *Translation options*, *Book queue*, *Work session* or
  *Progress* to collapse or expand it. ShioriShift remembers which sections are collapsed.
- **Unsaved story context**: if you change the story context (by hand, with *Analyze the book* or with the online
  data) and switch to another page or close the program without saving, ShioriShift asks whether to save the
  changes, discard them or stay.
- **Case-sensitive glossary terms**: a new *Match case* column in the *Glossary* page. A term marked this way applies
  only when written exactly like that, e.g. `Senior` → `Senpai` as a form of address without touching "my senior" or
  "a third-year senior". Saved as `match_case` in the glossary JSON; existing terms and their translation memory
  entries are unchanged.
- **Book description in the metadata** (`dc:description`) is translated too, paragraph by paragraph, keeping the HTML
  paragraphs that many EPUBs use there. Stored in the translation memory; if it fails the original stays and the
  report says so.
- **Per-book key that tells volumes apart.** Two volumes with the same file name (e.g. `Title - Author.epub` in
  different folders) shared the book glossary, the story context and the memory statistics. The key is now the file
  name plus a short fingerprint of the book (its unique identifier in the OPF, otherwise title, author and language):
  `Title - Author_3fa2c1d0_glossary.json`. A book moved to another folder keeps its key. The files of 1.1
  (`<file name>_glossary.json`, `_story_context.json` and the memory rows) are taken over by the first book opened
  with that name that they belong to; when the story context names another volume, they are left alone.
- **Japanese honorifics per book**: *Keep (Tanaka-san, Yuki-senpai)* or *Adapt to the target language (Tanaka, the
  teacher)* in the *Story context* page, saved with the context (and shared with the other volumes of the series).
  It applies to Japanese sources and to translations that keep the honorifics; additional instructions and the
  glossary take precedence. Only paragraphs that contain an honorific (romanized, or さん/くん/先輩/先生… in Japanese)
  change their memory key, so switching does not retranslate the rest.
- **Spell check for more target languages**: word lists for English, French, Spanish, Portuguese (also Brazilian),
  German and Dutch, with light morphology rules (endings, prefixes, Spanish enclitics, German and Dutch compounds)
  and invented forms of irregular verbs (*teached*, *ponido*, *prendu*, *fazido*). `tools/build_wordlist.py` without
  arguments rebuilds all shipped lists.
- **epubcheck validation (optional)**: after writing, if [epubcheck](https://github.com/w3c/epubcheck) is installed
  (path in *Settings*, `EPUBCHECK` variable, `epubcheck` in the PATH or the `epubcheck` Python package; Java for
  `epubcheck.jar`), the translated EPUB is validated. When it has errors the original is validated too and only the
  new errors go to the report. Not installed: nothing happens. *Cancel* stops the validation too (the EPUB is already
  written). A `.bat`/`.cmd` wrapper gets a temporary copy of the EPUB with a plain name, never a path with characters
  that `cmd.exe` would interpret (`&`, `|`, `%`…).
- **Windows installer** next to the portable `.zip`: `ShioriShift-vX.Y.Z-windows-x64-setup.exe` (Inno Setup) installs
  for the current user without administrator rights (or for all users), with Start menu entry and optional desktop
  icon. The installed copy keeps models, memory, settings and logs in `%LOCALAPPDATA%\ShioriShift`, so updating or
  uninstalling does not touch them (the uninstaller asks whether to delete them). The update check offers the
  installer to installed copies and the archive to portable ones. `build.ps1 -Installer` builds it locally.
- **CPU temperature hint**: when Windows gives no CPU temperature, the *Monitor* page explains how to get it
  (LibreHardwareMonitor with the web server on), with a button to download it and one to hide the CPU temperature;
  it can be shown again in *Settings → Appearance*. Hidden, ShioriShift also stops looking for it.
- Release notes are taken from this changelog automatically (`tools/release_notes.py`), in both languages.

**Changed**
- **Resuming now follows the same steps as an uninterrupted run** (same batches, context and memory keys; the model
  itself is not deterministic, so the wording can still differ where a segment had to be translated again).
  - The translation memory is read batch by batch instead of all at the start: a segment identical to one translated
    a moment earlier reuses that text, in a continuous run as after a suspension.
  - The context of the previous paragraphs sent with each batch is now the last three paragraphs that come before the
    batch in the chapter, not the last ones accepted. It depends only on the text, so it is the same after a resume.
  - The targeted review can be resumed: the outcome of each reviewed paragraph is stored in the memory, already
    reviewed paragraphs are not sent to the model again, and frequent words and flagged paragraphs are computed on the
    original drafts, as in a single run. A model error during the review is not stored, so it is retried next time.
- The estimated time left and the active time ignore pauses.
- When llama.cpp or Ollama is already up to date, the *Models* and *Engine* pages show only a small "✓ Everything up
  to date" mark instead of the version message (the details are in the tooltip). The full message is shown only when
  an update exists.
- `.gitignore`: the `Claude outputs/` folder is excluded.

**Fixed**
- **Chapters narrated by another character** (web novels and light novels that switch point of view with headers
  such as `—Miyuki’s Perspective—`, `(Ai’s POV)`, `Side: Kondo`, `美雪視点`): the prompt always described the main
  narrator, so female narrators were translated with masculine agreement ("sono rimasto" said by Miyuki). Now every
  header is recognised, matched to the characters of the story context (full name, first name, alias, or a role such
  as "Kondo's Father" / "Aida Mother"), and from there to the next header or the end of the chapter the prompt says who
  is speaking and with which grammatical gender. A batch never mixes two narrators; the narrator is part of the
  translation memory key, so these paragraphs are translated again with the right agreement, and everything else is
  reused. Narrators with no gender in the story context are listed once in the report. Retranslating a segment in the
  correction editor uses the same narrator.
- **Italian narrative tense**: the translation switched between passato prossimo and passato remoto inside the same
  scene, because each batch chose on its own. The Italian rules now ask for passato remoto + imperfetto for past
  narration throughout the book (passato prossimo only in dialogue), and the review checklist fixes narrative verbs in
  the passato prossimo, plus "un'" before masculine nouns and "ed"/"ad" before consonants.
- After a resume, segments accepted in an earlier run although they did not follow the glossary were missing from the
  report; the "glossary not followed" entries are now rebuilt.
- Two messages of the *Translate* page were shown in Italian in the English interface: "No remaining issues: all
  corrections have been applied." and "Report not found:".
- On Windows the CPU temperature was often missing from the *Monitor* page (both in *System* and in the chart). It
  was read only from LibreHardwareMonitor/OpenHardwareMonitor or from an ACPI class that needs administrator rights,
  and after the first failure ShioriShift never looked again. New sources: the LibreHardwareMonitor web server
  (`http://127.0.0.1:8085`) and the Windows "Thermal Zone Information" counter, which works without administrator
  rights. When no source answers, the search is repeated every 5 minutes. The tooltip of the value shows its source.
  On some PCs Windows provides no CPU temperature at all; there the page explains how to get it with
  LibreHardwareMonitor.
- The CPU temperature from the LibreHardwareMonitor web server could stay "n/a" even with the server running:
  the request went through the Windows system proxy, a BOM at the start of the answer made the JSON unreadable
  without any message, and after a failed search the server was asked again only after 5 minutes. Now the request
  to `127.0.0.1` ignores proxies, the BOM is accepted, the web server is retried every 15 seconds (PowerShell still
  every 5 minutes) and the log says why it is not usable. Recent LibreHardwareMonitor versions no longer publish the
  sensors through WMI, so the web server is the way to go.

### 1.1.0 — 2026-12-05

**Added**
- **Spell check** (option, on by default): at the end of the book every word of the translation is looked up in a
  word list of the target language (`app/resources/wordlists/<lang>.txt.gz`, from wordfreq, CC BY-SA 4.0); for
  Italian, clitics and regular endings are recognized so rare conjugations are not flagged. Proper names, words that
  also appear in the original, glossary/story terms and words repeated throughout the book are ignored. Invented words
  (*allanammo*, *rincorriromi*, *concozionato*) are listed in the report as "possibly non-existent words".
- **Targeted review** (option, on by default): only the flagged paragraphs are sent back to the model with the source
  and the suspicious words; the correction is kept only if it removes them and still follows the glossary. Much
  faster than the full second pass.
- **Side-by-side review** (*Side-by-side review…* button, also offered at the end of a translation): original and
  translation paragraph by paragraph in a self-contained HTML page (filters, search, highlighted words) plus a CSV.
  Checks: untranslated text, unusual length, different numbers, unbalanced quotes, straight apostrophes/quotes,
  source-language words, untranslated titles (e.g. *Miss*), non-existent words, glossary not followed. Works on any
  pair of EPUBs, including books translated with earlier versions.
- Italian prompt: rules for titles and honorifics (*Duke → Duca*, *Count → Conte*, *Baron → Barone*; *Lord Lang*
  stays; *my lord* → *mio signore*; *Miss* → *signorina*).
- Review prompt (second pass): Italian checklist of false friends and calques (*grudge* = *rancore*, *actually*,
  *eventually*, *realize*…), invented words and agreement; it now also receives the glossary and the custom instructions.
- Optional online series lookup in *Story context*: AniList (characters, genders, aliases, synopsis without
  spoilers), Wikipedia (summary and official title in the target language) and the series' Fandom wiki (guessed
  automatically or entered by hand: infobox genders/aliases, world-specific terms). Only characters and terms that
  appear in the book are kept; the data is passed to the analysis as reference and also fills unknown genders and
  aliases without overwriting what you entered. A *Fill in from online data only* button works without the model.
  Only the series title is sent; responses are cached for 14 days in `cache/web/`.
- *Source* column in the characters table (book or online source).
- **Glossary enforcement.** After each translation ShioriShift checks that the locked glossary terms found in the
  source are rendered as in the glossary (tolerant to gender and plural: *Lama di Mana* → *Lame di Mana*). If not,
  the segment is retried with the terms highlighted in the prompt; if it still fails the best version is kept and
  listed in the report as "glossary not followed" (never the untranslated original). The review pass can no longer
  undo glossary terms.
- **Glossary-aware translation memory.** The memory key includes a fingerprint of the glossary terms in the segment:
  after a glossary change only the segments containing the changed terms are retranslated, everything else is reused.
- **Series glossary** (`epub_context/series/<series>_glossary.json`, new *Series (all volumes)* tab): priority
  story terms < global < series < book.
- **Typography normalization** (option, on by default): quotation marks (“ ”, « », "), ellipses (… / ...),
  apostrophes (’ / ') and em-dash spacing follow the dominant style of the original book; a closing or opening
  quotation mark the model forgot is restored when the original has it.
- **Translation credit** (option, on by default): a line such as *“Traduzione in italiano a cura di ShioriShift by
  LainX84 mediante AI”* is added right after the original translator's line on the copyright page (same style), and a
  `dc:contributor` with MARC role `trl` is added to the OPF. The original credit is left unchanged.
- **Update check**: at startup (at most once a day, can be turned off in *Settings → Updates*) ShioriShift asks the
  GitHub Releases of the project whether a newer version exists; if so, a button in the sidebar opens the release
  notes with links to the release page and to the package for your system (Windows, Linux, macOS Intel/Apple
  Silicon). Manual *Check for updates* button, optional preview (beta) versions, *Skip this version*. Nothing is
  downloaded or installed automatically and no personal data is sent.
- CI: building a release fails if the tag (e.g. `v1.1.0`) does not match `__version__` in `app/__init__.py` and
  `pyproject.toml`, so the update check always compares the right numbers.

**Changed**
- Python 3.11.4 or later is required (safe extraction of the llama.cpp archives).
- After the update a few segments are translated again instead of being taken from the translation memory: those whose
  text sent to the model changed (ruby, punctuation-only spans, names such as *Will*). The rest of the memory is reused.
- Glossary: names that are also common words (*Will*, *Rose*, *Hope*…) must be capitalized in the text to match; all
  other terms still ignore case.
- An unknown language code now falls back to English instead of creating a made-up language.
- Ruby (furigana) is removed in the translation; the base text is translated.

**Fixed**
- Glossary check: the words of a term must be in sequence (at most two short linking words in between), so
  *Accademia Aristocratica Reale* no longer counts as *Accademia Reale*.
- Typography: apostrophes at the end of a word (*un po'*) are now made curly too, unless the text uses straight
  single quotation marks.
- Volume numbers in file names with underscores (`Magirevo_v01_Eng`) were not recognized, so the series key
  included the volume.
- A story context saved for another volume with the same file name (e.g. Vol. 9) is no longer loaded for Vol. 1:
  narrator, point of view and summary could be wrong.
- Fandom infobox: an empty field (`| alias =`) took the next line as its value (`| race = Vampire` ended up among
  the aliases).

- **EPUB reading and writing**
  - Chapters not encoded in UTF-8 (Shift_JIS, latin-1, UTF-16) are decoded correctly and written as UTF-8. Before, their text could disappear or come out garbled.
  - Malformed XHTML (bare `&` or `<`, unclosed `<br>`) is repaired instead of silently losing text, and every repair is listed in the report.
  - Zip entry names that are not flagged as UTF-8 are read correctly.
  - Duplicate zip entries are skipped. Unchanged entries keep their original compression and bytes.
  - Spine entries with no file are reported.
  - If saving fails, no `.tmp` file is left behind.
- **Ruby (furigana)**: the base text now reaches the model and is translated. The readings are dropped in the translation.
- **Language**: the target language is also set on inner elements and on documents without text. The OPF keeps a single `dc:language`, and `dcterms:modified` is updated. XHTML 1.1 files no longer get an invalid `lang` attribute.
- **Round-trip fidelity**: local namespace prefixes, spaces inside a tag wrapping a whole paragraph, and literal text such as `<x1/>` are preserved.
- **Translation credit**: manual corrections are applied to the copyright page even when it has the credit line, and the credit is not added twice.
- **Model answers that are now rejected and retried instead of being accepted**:
  - cut off by the token limit or by a dropped connection;
  - Japanese text left untranslated, or the original echoed back;
  - an answer with no letters;
  - invented tags.
  Pieces of very long paragraphs that fail are reported and are not stored in the memory.
- **Errors the book now survives**:
  - Rate limits (429) and temporary errors are retried with backoff, honouring `Retry-After`. If the server stays down, the job stops cleanly and can be resumed.
  - A non-JSON answer from a proxy no longer crashes the job.
  - Unicode line separators in streams no longer lose text.
- **Errors that now stop the book with a clear message**: invalid API keys and missing models (401/403/404), and the same error repeated 5 times in a row. Before, the book was "completed" with the original text.
- **Built-in engine**:
  - `llama-server` is always stopped after a load timeout or a cancel.
  - A busy fixed port is detected before starting.
  - The fallback for older builds also removes `-ctk`/`-ctv`.
- **Context budget**: every request is sized from its real prompt (glossary, story, instructions) and never exceeds the context.
- **Interface and settings**:
  - *Cancel* works while the model is loading.
  - Stopping the engine no longer freezes the window.
  - The engine cannot be stopped, and models cannot be deleted, while a translation is running.
  - Settings and API keys are written atomically. A corrupted `secrets.json` is set aside instead of losing the other keys.
- **Downloads**:
  - Hugging Face downloads verify SHA-256 and resume safely with `If-Range`.
  - An oversized `.part` file no longer blocks the download.
  - llama.cpp archives are checked against their SHA-256 digest, and extraction uses the safe `data` filter. Python 3.11.4 or later is now required.
- **Glossary**:
  - Japanese/Chinese terms are found inside running text.
  - Capitalized names that are also common words (*Will*, *Rose*, *Hope*) are matched case-sensitively.
  - Names followed by honorifics (*Kirito-kun*) are recognized.
  - Terms are no longer matched across two paragraphs.
- **Prompts**:
  - For Japanese sources, names are romanized in Hepburn and 「」/『』 become the target language's dialogue quotes.
  - Honorifics are kept consistently unless your custom instructions say otherwise.
  - Book text can no longer be read as instructions.
- **Response parser**: tolerates extra attributes, code fences, trailing notes and preambles.
- **Typography**: Japanese corner quotes and `……` are converted, and dialogue dashes are no longer glued.
- **Story context**:
  - The first-person narrator's gender is used even when the narrator has no name.
  - Genders are normalized (*F*, *female*, *femmina*).
  - A truncated analysis is recovered.
- **Spell check**: regular forms of irregular Italian verbs (*prendetti*, *scrivuto*) are flagged.
- **Language codes**: `zh-TW`, `pt_BR` and `jp` are recognized, and unknown codes no longer create fake languages.
- **Review export**: the CSV is protected against spreadsheet formula injection, and the language codes in the HTML are escaped.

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

### 1.2.0 — 2026-12-11

**Aggiunto**
- **Sessione di traduzione che sopravvive a un riavvio.** Lo stato della traduzione in corso (libro, file di
  destinazione, coda, tempo già lavorato, modello e lingua di arrivo) viene tenuto in `config/session.json`. Se
  ShioriShift si chiude o il computer si spegne a metà libro, al successivo avvio la pagina *Traduci* propone
  **Riprendi**. Tutto ciò che era già stato validato è nella memoria di traduzione: il lavoro validato non si perde
  e non viene ritradotto *Interrompi* e la chiusura della finestra
  ora offrono di fermarsi a fine lotto (non si rifà nulla) o subito (si rifà solo il lotto in corso).
- **Limite di tempo per sessione** (opzione, disattivata di serie): dopo i minuti scelti di lavoro effettivo (le
  pause non contano) la traduzione viene sospesa, sempre alla fine del lotto in corso e mai a metà. Facoltativamente
  si spegne anche il motore integrato, per liberare VRAM e RAM. Riprendendo più tardi si seguono gli stessi passi
  di una traduzione mai interrotta.
- **Leggi la parte tradotta…** mentre il libro si sta traducendo: ShioriShift scrive un EPUB di anteprima
  (`<nome>_anteprima.epub`, accanto al file di destinazione) con i segmenti già tradotti, correzioni manuali comprese,
  e il testo originale per il resto, poi lo apre in un lettore integrato (capitoli nell'ordine di lettura, titoli
  dall'indice, immagini, ruby reso come *base (lettura)*). L'anteprima non chiama mai il modello e usa le stesse chiavi
  della memoria e la stessa tipografia del lavoro vero: ciò che leggi è ciò che finirà nel libro.
  L'anteprima viene eliminata quando il libro è completato.
- **Azione al termine**: nessuna, chiudi ShioriShift, spegni o sospendi il computer quando la traduzione (o l'intera
  coda) è finita, dopo un conto alla rovescia che si può annullare. Prima si salva tutto e si ferma il motore
  integrato. L'azione può partire anche quando si raggiunge il limite di tempo.
  Per sicurezza *spegni* e *sospendi* non vengono mai ricordate: tornano a *nessuna* dopo l'esecuzione, dopo un
  annullamento e a ogni avvio del programma; mentre sono attive la pagina *Traduci* mostra un avviso. Se c'è altro
  lavoro aperto (correzioni non salvate, un download) l'azione chiede prima conferma.
- **Pagina Monitor**: statistiche della traduzione (segmenti completati e presi dalla memoria, parole, token generati,
  token/s medi e recenti, segmenti al minuto, tempo residuo stimato, richieste, richieste fallite e nuovi tentativi,
  tempo attivo) e stato del sistema (CPU, RAM, carico della GPU, VRAM, temperature, consumo della GPU, CPU e memoria
  del processo `llama-server`), con grafici. Fonti: psutil, `nvidia-smi`, sysfs/hwmon per le GPU AMD su Linux.
  I valori che il sistema non fornisce risultano non disponibili; su macOS alcuni valori mancano.
- **Aggiornamenti dei modelli**: ShioriShift controlla se i modelli GGUF scaricati da Hugging Face sono cambiati nel
  loro repository (per dimensione, oppure per impronta SHA-256 su richiesta, più lenta) e può scaricare la nuova
  versione. Il nuovo file viene scritto come `.part` e sostituisce il vecchio solo dopo la verifica: il modello
  vecchio resta usabile fino alla fine e un download interrotto non lascia mai un GGUF rovinato. I download vengono
  annotati in `LLM/.shiorishift_models.json`; i modelli che non vengono da Hugging Face (o che non stanno in una
  cartella `autore__nome`) non si possono controllare. I modelli di Ollama vengono confrontati con il registro
  ufficiale: se c'è una versione più recente, ShioriShift indica di eseguire `ollama pull <modello>`.
- **Aggiornamenti del motore**: una nuova release di llama.cpp per la tua build (CUDA, Vulkan, Metal, CPU) viene
  segnalata e si può installare dopo aver fermato il motore; per Ollama la versione installata viene confrontata con
  l'ultima release su GitHub e compare solo un avviso con il link, perché Ollama si aggiorna da sé con il suo
  programma di installazione.
- **Controllo automatico giornaliero** degli aggiornamenti di modelli e motore (due opzioni in *Impostazioni*,
  entrambe attive di serie). Gli errori di rete durante il controllo automatico finiscono solo nel log.
- **Sezioni contraibili** in *Traduci*: un clic sul titolo di *Opzioni di traduzione*, *Coda di libri*, *Sessione di
  lavoro* o *Avanzamento* la contrae o la riapre. ShioriShift ricorda quali sezioni sono contratte.
- **Contesto della storia non salvato**: se modifichi il contesto della storia (a mano, con *Analizza il libro* o con
  i dati online) e passi a un'altra pagina o chiudi il programma senza salvare, ShioriShift chiede se salvare le
  modifiche, scartarle o restare.
- **Termini del glossario con le maiuscole esatte**: nuova colonna *Maiuscole esatte* nella pagina *Glossario*. Un
  termine così vale solo scritto esattamente in quel modo, per esempio `Senior` → `Senpai` come appellativo senza
  toccare «my senior» o «a third-year senior». Salvato come `match_case` nel JSON del glossario; i termini esistenti e
  le loro voci nella memoria di traduzione non cambiano.
- **Descrizione del libro nei metadati** (`dc:description`) tradotta anch'essa, paragrafo per paragrafo, mantenendo i
  paragrafi HTML che molti EPUB usano lì. Salvata nella memoria di traduzione; se non riesce resta l'originale e il
  report lo segnala.
- **Chiave per libro che distingue i volumi.** Due volumi con lo stesso nome di file (es. `Titolo - Autore.epub` in
  cartelle diverse) condividevano il glossario del libro, il contesto della storia e il conteggio della memoria. La
  chiave ora è il nome del file più una breve impronta del libro (l'identificatore univoco dell'OPF, altrimenti
  titolo, autore e lingua): `Titolo - Autore_3fa2c1d0_glossary.json`. Un libro spostato in un'altra cartella mantiene
  la sua chiave. I file della 1.1 (`<nome del file>_glossary.json`, `_story_context.json` e le righe della memoria)
  vengono presi dal primo libro aperto con quel nome a cui appartengono; se il contesto indica un altro volume
  restano dove sono.
- **Onorifici giapponesi per libro**: *Mantieni (Tanaka-san, Yuki-senpai)* o *Adatta alla lingua d'arrivo (Tanaka,
  il professore)* nella pagina *Contesto della storia*, salvato con il contesto (e condiviso con gli altri volumi della
  serie). Vale per gli originali giapponesi e per le traduzioni che conservano gli onorifici; istruzioni aggiuntive e
  glossario hanno la precedenza. Cambiano chiave nella memoria solo i paragrafi che contengono un onorifico
  (romanizzato, o さん/くん/先輩/先生… in giapponese), quindi cambiando scelta il resto non viene ritradotto.
- **Controllo ortografico per altre lingue d'arrivo**: elenchi di parole per inglese, francese, spagnolo, portoghese
  (anche del Brasile), tedesco e olandese, con regole di morfologia leggere (desinenze, prefissi, enclitici spagnoli,
  parole composte tedesche e olandesi) e le forme inventate dei verbi irregolari (*teached*, *ponido*, *prendu*,
  *fazido*). `tools/build_wordlist.py` senza argomenti rigenera tutti gli elenchi distribuiti.
- **Validazione con epubcheck (facoltativa)**: dopo la scrittura, se [epubcheck](https://github.com/w3c/epubcheck) è
  installato (percorso in *Impostazioni*, variabile `EPUBCHECK`, `epubcheck` nel PATH o pacchetto Python `epubcheck`;
  Java per `epubcheck.jar`), l'EPUB tradotto viene validato. Se ha errori si valida anche l'originale e nel report
  finiscono solo quelli nuovi. Se non è installato non succede nulla. *Annulla* interrompe anche la validazione
  (l'EPUB è già scritto). A uno script `.bat`/`.cmd` viene passata una copia temporanea dell'EPUB con un nome semplice,
  mai un percorso con caratteri che `cmd.exe` interpreterebbe (`&`, `|`, `%`…).
- **Setup per Windows** accanto allo `.zip` portabile: `ShioriShift-vX.Y.Z-windows-x64-setup.exe` (Inno Setup) installa
  per l'utente corrente senza diritti di amministratore (o per tutti gli utenti), con la voce nel menu Start e l'icona
  sul desktop facoltativa. La copia installata tiene modelli, memoria, impostazioni e log in
  `%LOCALAPPDATA%\ShioriShift`, quindi aggiornare o disinstallare non li tocca (la disinstallazione chiede se
  eliminarli). Il controllo degli aggiornamenti propone il setup alle copie installate e l'archivio a quelle
  portabili. `build.ps1 -Installer` lo crea anche in locale.
- **Avviso sulla temperatura della CPU**: quando Windows non la fornisce, la pagina *Monitor* spiega come ottenerla
  (LibreHardwareMonitor con il server web attivo), con un pulsante per scaricarlo e uno per nascondere la temperatura
  della CPU; si può rimostrare in *Impostazioni → Aspetto*. Se è nascosta ShioriShift smette anche di cercarla.
- Le note di rilascio vengono prese automaticamente da questo changelog (`tools/release_notes.py`), in entrambe le lingue.

**Modificato**
- **Riprendere ora segue gli stessi passi di una corsa mai interrotta** (stessi lotti, contesto e chiavi della
  memoria; il modello non è deterministico, quindi dove un segmento va ritradotto il testo può comunque cambiare).
  - La memoria di traduzione si consulta lotto per lotto invece che tutta all'inizio: un segmento identico a uno
    tradotto poco prima riusa quel testo, sia in un'esecuzione continua sia dopo una sospensione.
  - Il contesto dei paragrafi precedenti inviato con ogni lotto è ora formato dagli ultimi tre paragrafi che precedono
    il lotto nel capitolo, non dagli ultimi accettati. Dipende solo dal testo, quindi è uguale dopo una ripresa.
  - La revisione mirata è riprendibile: l'esito di ogni paragrafo rivisto viene salvato nella memoria, i paragrafi già
    rivisti non tornano al modello e le parole frequenti e i paragrafi segnalati si calcolano sulle bozze originali,
    come in una corsa unica. Un errore del modello durante la revisione non viene salvato, così la volta dopo si riprova.
- Il tempo residuo stimato e il tempo attivo non contano le pause.
- Quando llama.cpp o Ollama sono già aggiornati, le pagine *Modelli* e *Motore* mostrano solo un piccolo segno
  «✓ Tutto aggiornato» al posto del messaggio con le versioni (i dettagli sono nel tooltip). Il messaggio completo
  compare solo quando c'è un aggiornamento.
- `.gitignore`: esclusa la cartella `Claude outputs/`.

**Corretto**
- **Capitoli narrati da un altro personaggio** (web novel e light novel che cambiano punto di vista con intestazioni
  come `—Miyuki’s Perspective—`, `(Ai’s POV)`, `Side: Kondo`, `美雪視点`): il prompt descriveva sempre il narratore
  principale, quindi le narratrici venivano tradotte al maschile («sono rimasto» detto da Miyuki). Ora ogni
  intestazione viene riconosciuta e collegata ai personaggi del contesto della storia (nome completo, nome proprio,
  alias o un ruolo come «Kondo's Father» / «Aida Mother»), e da lì fino all'intestazione successiva o alla fine del
  capitolo il prompt dice chi parla e con quale genere grammaticale. Un lotto non mescola mai due narratori; il
  narratore fa parte della chiave della memoria di traduzione, quindi questi paragrafi vengono ritradotti con la
  concordanza giusta e tutto il resto viene riusato. I narratori senza genere nel contesto della storia sono elencati
  una volta nel report. La ritraduzione di un segmento nell'editor delle correzioni usa lo stesso narratore.
- **Tempi narrativi in italiano**: la traduzione passava dal passato prossimo al passato remoto nella stessa scena,
  perché ogni lotto sceglieva per conto suo. Le regole per l'italiano chiedono ora passato remoto + imperfetto per la
  narrazione al passato in tutto il libro (passato prossimo solo nei dialoghi), e la lista di controllo della
  revisione corregge i verbi narrativi al passato prossimo, oltre a «un'» davanti ai nomi maschili e «ed»/«ad»
  davanti a consonante.
- Dopo una ripresa mancavano nel report i segmenti accettati in un'esecuzione precedente pur non rispettando il
  glossario; le voci «glossario non rispettato» ora vengono ricostruite.
- Due messaggi della pagina *Traduci* comparivano in italiano nell'interfaccia inglese: «Nessuna segnalazione residua:
  tutte le correzioni sono state applicate.» e «Report non trovato:».
- Su Windows la temperatura della CPU spesso mancava nella pagina *Monitor* (sia in *Sistema* sia nel grafico). Veniva
  letta solo da LibreHardwareMonitor/OpenHardwareMonitor o da una classe ACPI che richiede i diritti di
  amministratore, e dopo il primo fallimento ShioriShift non la cercava più. Nuove fonti: il server web di
  LibreHardwareMonitor (`http://127.0.0.1:8085`) e il contatore «Thermal Zone Information» di Windows, che funziona
  senza diritti di amministratore. Se nessuna fonte risponde, la ricerca si ripete ogni 5 minuti. Il tooltip del
  valore indica la fonte. Su alcuni PC Windows non fornisce alcuna temperatura della CPU; lì la pagina spiega come
  ottenerla con LibreHardwareMonitor.
- La temperatura della CPU dal server web di LibreHardwareMonitor poteva restare «n/d» anche con il server attivo:
  la richiesta passava dal proxy di sistema di Windows, un BOM all'inizio della risposta rendeva il JSON illeggibile
  senza alcun messaggio, e dopo una ricerca fallita il server veniva interrogato di nuovo solo dopo 5 minuti. Ora la
  richiesta a `127.0.0.1` ignora i proxy, il BOM è accettato, il server web viene riprovato ogni 15 secondi
  (PowerShell sempre ogni 5 minuti) e il log dice perché non è utilizzabile. Le versioni recenti di
  LibreHardwareMonitor non pubblicano più i sensori tramite WMI: la strada è il server web.

### 1.1.0 — 2026-12-05

**Aggiunto**
- **Controllo ortografico** (opzione, attiva di default): a fine libro ogni parola della traduzione viene cercata in un
  elenco di parole della lingua di arrivo (`app/resources/wordlists/<lingua>.txt.gz`, da wordfreq, CC BY-SA 4.0); per
  l'italiano vengono riconosciuti enclitici e desinenze regolari, così le coniugazioni rare non diventano falsi
  allarmi. Si ignorano nomi propri, parole presenti anche nell'originale, termini del glossario e della storia e parole
  ripetute in tutto il libro. Le parole inventate (*allanammo*, *rincorriromi*, *concozionato*) finiscono nel report
  come «possibili parole inesistenti».
- **Revisione mirata** (opzione, attiva di default): solo i paragrafi segnalati vengono rimandati al modello con
  l'originale e le parole sospette; la correzione si tiene solo se le elimina e rispetta ancora il glossario. Molto più
  veloce della seconda passata completa.
- **Revisione affiancata** (pulsante *Revisione affiancata…*, proposto anche a fine traduzione): originale e
  traduzione paragrafo per paragrafo in una pagina HTML autonoma (filtri, ricerca, parole evidenziate) più un CSV.
  Controlli: testo non tradotto, lunghezza anomala, numeri diversi, virgolette sbilanciate, apostrofi/virgolette
  dritti, parole della lingua d'origine, titoli non tradotti (es. *Miss*), parole inesistenti, glossario non
  rispettato. Funziona su qualsiasi coppia di EPUB, anche libri tradotti con versioni precedenti.
- Prompt italiano: regole per titoli e appellativi (*Duke → Duca*, *Count → Conte*, *Baron → Barone*; *Lord Lang*
  resta; *my lord* → *mio signore*; *Miss* → *signorina*).
- Prompt di revisione (seconda passata): elenco di falsi amici e calchi per l'italiano (*grudge* = *rancore*,
  *actually*, *eventually*, *realize*…), parole inventate e concordanze; ora riceve anche il glossario e le istruzioni
  personalizzate.
- Ricerca online facoltativa della serie in *Contesto storia*: AniList (personaggi, genere, alias, trama senza
  spoiler), Wikipedia (riassunto e titolo ufficiale nella lingua di destinazione) e la wiki Fandom della serie
  (trovata in automatico o indicata a mano: genere/alias dalle infobox, termini del mondo narrativo). Si tengono solo
  i personaggi e i termini che compaiono nel libro; i dati vengono passati all'analisi come riferimento e completano
  anche generi e alias mancanti senza sovrascrivere quello che hai inserito. Il pulsante *Completa solo dai dati
  online* funziona anche senza il modello. Viene inviato solo il titolo della serie; le risposte restano in cache per
  14 giorni in `cache/web/`.
- Colonna *Fonte* nella tabella dei personaggi (libro o fonte online).
- **Rispetto del glossario.** Dopo ogni traduzione ShioriShift controlla che i termini bloccati presenti
  nell'originale siano resi come da glossario (con tolleranza per genere e plurale: *Lama di Mana* → *Lame di Mana*).
  Altrimenti il segmento viene ritradotto con i termini evidenziati nel prompt; se non basta si tiene la versione
  migliore e la si segnala nel report come «glossario non rispettato» (mai il testo originale non tradotto).
  La passata di revisione non può più annullare i termini del glossario.
- **Memoria di traduzione legata al glossario.** La chiave della memoria include un'impronta dei termini del
  glossario presenti nel segmento: dopo una modifica al glossario vengono ritradotti solo i segmenti che contengono i
  termini cambiati, tutto il resto viene riusato.
- **Glossario della serie** (`epub_context/series/<serie>_glossary.json`, nuova scheda *Serie (tutti i volumi)*):
  priorità termini della storia < globale < serie < libro.
- **Uniformazione tipografica** (opzione, attiva di default): virgolette (“ ”, « », "), puntini di sospensione
  (… / ...), apostrofi (’ / ') e spaziatura dei trattini lunghi seguono lo stile dominante del libro originale; la
  virgoletta di chiusura o apertura dimenticata dal modello viene ripristinata quando l'originale ce l'ha.
- **Credito della traduzione** (opzione, attiva di default): una riga come *«Traduzione in italiano a cura di
  ShioriShift by LainX84 mediante AI»* viene aggiunta subito dopo quella del traduttore originale nella pagina del
  copyright (stesso stile), e nell'OPF un `dc:contributor` con ruolo MARC `trl`. Il credito originale resta invariato.
- **Verifica aggiornamenti**: all'avvio (al massimo una volta al giorno, disattivabile in *Impostazioni →
  Aggiornamenti*) ShioriShift chiede alle Release GitHub del progetto se esiste una versione più recente; in quel caso
  un pulsante nella barra laterale apre le note della release con i link alla pagina della release e al pacchetto per
  il tuo sistema (Windows, Linux, macOS Intel/Apple Silicon). Pulsante *Verifica aggiornamenti* manuale, versioni di
  anteprima (beta) facoltative, *Ignora questa versione*. Nulla viene scaricato o installato da solo e non viene
  inviato alcun dato personale.
- CI: la build di una release si ferma se il tag (es. `v1.1.0`) non corrisponde a `__version__` in `app/__init__.py`
  e in `pyproject.toml`, così la verifica aggiornamenti confronta sempre i numeri giusti.

**Modificato**
- Serve Python 3.11.4 o successivo (estrazione sicura degli archivi di llama.cpp).
- Dopo l'aggiornamento alcuni segmenti vengono ritradotti invece di essere presi dalla memoria di traduzione: quelli il
  cui testo inviato al modello è cambiato (ruby, span di sola punteggiatura, nomi come *Will*). Il resto della memoria
  viene riutilizzato.
- Glossario: i nomi che sono anche parole comuni (*Will*, *Rose*, *Hope*…) devono avere la maiuscola nel testo per
  essere trovati; tutti gli altri termini continuano a ignorare le maiuscole.
- Un codice lingua sconosciuto ora diventa inglese invece di creare una lingua fittizia.
- Il ruby (furigana) viene tolto nella traduzione; il testo base viene tradotto.

**Corretto**
- Controllo del glossario: le parole di un termine devono essere in sequenza (al massimo due parolette di
  collegamento in mezzo), quindi *Accademia Aristocratica Reale* non vale più come *Accademia Reale*.
- Tipografia: anche gli apostrofi a fine parola (*un po'*) diventano curvi, a meno che il testo usi virgolette
  singole dritte.
- I numeri di volume nei nomi di file con trattino basso (`Magirevo_v01_Eng`) non venivano riconosciuti, quindi la
  chiave della serie includeva il volume.
- Un contesto della storia salvato per un altro volume con lo stesso nome di file (es. Vol. 9) non viene più caricato
  per il Vol. 1: narratore, punto di vista e riassunto potevano essere sbagliati.
- Infobox Fandom: un campo vuoto (`| alias =`) prendeva come valore la riga successiva (`| race = Vampire` finiva
  tra gli alias).

- **Lettura e scrittura degli EPUB**
  - I capitoli non codificati in UTF-8 (Shift_JIS, latin-1, UTF-16) vengono decodificati correttamente e scritti in UTF-8. Prima il loro testo poteva sparire o uscire rovinato.
  - L'XHTML malformato (`&` o `<` nudi, `<br>` non chiusi) viene riparato invece di perdere testo senza avviso, e ogni riparazione finisce nel report.
  - I nomi delle voci dello zip senza flag UTF-8 vengono letti correttamente.
  - Le voci duplicate vengono saltate. Le voci non modificate conservano compressione e byte originali.
  - Le voci della spine senza file vengono segnalate.
  - Se il salvataggio fallisce non resta il file `.tmp`.
- **Ruby (furigana)**: il testo base ora arriva al modello e viene tradotto. Le letture vengono tolte nella traduzione.
- **Lingua**: la lingua d'arrivo viene impostata anche sugli elementi interni e sui documenti senza testo. L'OPF tiene un solo `dc:language` e aggiorna `dcterms:modified`. I file XHTML 1.1 non ricevono più un attributo `lang` non valido.
- **Fedeltà della ricostruzione**: si conservano i prefissi dei namespace locali, gli spazi dentro un tag che avvolge tutto il paragrafo e il testo letterale come `<x1/>`.
- **Credito della traduzione**: le correzioni manuali si applicano anche alla pagina del copyright con la riga di credito, e il credito non viene aggiunto due volte.
- **Risposte del modello ora scartate e ritentate invece di essere accettate**:
  - tagliate dal limite di token o da una connessione interrotta;
  - testo giapponese rimasto non tradotto, o eco dell'originale;
  - risposta senza lettere;
  - tag inventati.
  I pezzi dei paragrafi molto lunghi che falliscono vengono segnalati e non finiscono nella memoria.
- **Errori a cui ora il libro sopravvive**:
  - Limiti di frequenza (429) ed errori temporanei vengono ritentati con attese crescenti, rispettando `Retry-After`. Se il server resta giù il lavoro si ferma in modo pulito e si può riprendere.
  - Una risposta non JSON di un proxy non fa più crashare il lavoro.
  - I separatori di riga Unicode negli stream non fanno più perdere testo.
- **Errori che ora fermano il libro con un messaggio chiaro**: chiavi API non valide e modelli inesistenti (401/403/404), e lo stesso errore ripetuto 5 volte di fila. Prima il libro risultava "completato" con il testo originale.
- **Motore integrato**:
  - `llama-server` viene sempre fermato dopo un timeout di caricamento o un annullamento.
  - Una porta fissa già occupata viene rilevata prima dell'avvio.
  - Il ripiego per le build vecchie toglie anche `-ctk`/`-ctv`.
- **Budget di contesto**: ogni richiesta viene dimensionata sul prompt reale (glossario, storia, istruzioni) e non supera mai il contesto.
- **Interfaccia e impostazioni**:
  - *Annulla* funziona durante il caricamento del modello.
  - Fermare il motore non blocca più la finestra.
  - Durante una traduzione non si può fermare il motore né eliminare i modelli.
  - Impostazioni e chiavi API vengono scritte in modo atomico. Un `secrets.json` corrotto viene messo da parte invece di far perdere le altre chiavi.
- **Download**:
  - I download da Hugging Face verificano lo SHA-256 e riprendono in modo sicuro con `If-Range`.
  - Un file `.part` troppo lungo non blocca più il download.
  - Gli archivi di llama.cpp vengono verificati con il loro digest SHA-256 ed estratti con il filtro sicuro `data`. Ora serve Python 3.11.4 o successivo.
- **Glossario**:
  - I termini giapponesi/cinesi vengono trovati dentro il testo.
  - I nomi con la maiuscola che sono anche parole comuni (*Will*, *Rose*, *Hope*) vengono confrontati rispettando le maiuscole.
  - I nomi seguiti da onorifici (*Kirito-kun*) vengono riconosciuti.
  - I termini non combaciano più a cavallo di due paragrafi.
- **Prompt**:
  - Con sorgente giapponese i nomi vengono romanizzati in Hepburn e 「」/『』 diventano le virgolette dei dialoghi della lingua d'arrivo.
  - Gli onorifici vengono mantenuti in modo coerente, salvo diversa indicazione nelle tue istruzioni.
  - Il testo del libro non può più essere letto come istruzioni.
- **Parser delle risposte**: tollera attributi in più, recinti di codice, note finali e preamboli.
- **Tipografia**: virgolette ad angolo giapponesi e `……` vengono convertite, e i trattini dei dialoghi non vengono più incollati.
- **Contesto della storia**:
  - Il genere del narratore in prima persona viene usato anche se il narratore non ha nome.
  - I generi vengono normalizzati (*F*, *female*, *femmina*).
  - Un'analisi troncata viene recuperata.
- **Controllo ortografico**: le forme regolari dei verbi irregolari italiani (*prendetti*, *scrivuto*) vengono segnalate.
- **Codici lingua**: vengono riconosciuti `zh-TW`, `pt_BR` e `jp`, e i codici sconosciuti non creano più lingue fittizie.
- **Export di revisione**: il CSV è protetto dalla formula injection nei fogli di calcolo e i codici lingua nell'HTML sono sottoposti a escape.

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

