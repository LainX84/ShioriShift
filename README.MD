<p align="center">
  <img src="docs/logo.png" width="96" alt="ShioriShift logo"/>
</p>

<h1 align="center">ShioriShift</h1>

<p align="center">
  Translate EPUB books with AI models running <b>on your own PC</b> — or through cloud APIs.<br/>
  Traduci libri EPUB con modelli di intelligenza artificiale <b>sul tuo PC</b> — o tramite API cloud.
</p>

<p align="center">
  <b>v1.2.0</b> · Python 3.11.4+ · Windows / Linux / macOS · by <a href="https://github.com/LainX84">LainX84</a><br/>
  <a href="#english">English</a> · <a href="#italiano">Italiano</a>
</p>

<p align="center">
  <a href="https://github.com/LainX84/ShioriShift/actions/workflows/build.yml"><img src="https://github.com/LainX84/ShioriShift/actions/workflows/build.yml/badge.svg" alt="Test &amp; Build"/></a>
  <a href="https://github.com/LainX84/ShioriShift/releases/latest"><img src="https://img.shields.io/github/v/release/LainX84/ShioriShift" alt="Release"/></a>
  <a href="LICENSE"><img src="https://img.shields.io/badge/license-GPL--3.0-blue" alt="License: GPL-3.0"/></a>
</p>

> [!IMPORTANT]
> **For DRM-free books you legally own, for personal use only. ShioriShift does not remove or bypass DRM.**
> See the [Disclaimer](#disclaimer).<br/>
> **Solo per libri senza DRM che possiedi legalmente, per uso personale. ShioriShift non rimuove né aggira i DRM.**
> Vedi le [Avvertenze legali](#avvertenze-legali).

<p align="center">
  <img src="docs/screenshots/en/03-progress.png" width="860" alt="Translation in progress"/>
</p>

---

<a id="english"></a>
## 🇬🇧 English

### What it does

ShioriShift turns an EPUB into a translated EPUB while keeping **structure, images, CSS, table of contents
and inline formatting** (italics, bold, links, anchors) exactly as they were. It is designed to work well with the
models you can actually run at home, including **MoE models** that fit in an 8 GB GPU thanks to expert offloading.

- **Built-in engine** – no Ollama or LM Studio required. The app downloads the official
  [llama.cpp](https://github.com/ggml-org/llama.cpp) build for your GPU (CUDA, Vulkan, Metal or CPU) and runs it for you.
- **Models from Hugging Face** – recommended models are downloaded in one click (resumable downloads), or import any
  `.gguf` file you already have. Everything lives in the `LLM/` folder.
- **Hardware-aware suggestions** – GPU, VRAM, RAM and CPU are detected and every model gets a fit and speed estimate.
- **MoE ready** – models such as *Gemma 4 26B-A4B* or *Qwen 3.6 35B-A3B* keep their experts in system RAM, so a
  26-35B model runs on an 8 GB GPU with 32 GB of RAM.
- **Other engines** – Ollama, LM Studio, any OpenAI-compatible server, or cloud APIs (OpenAI, Google Gemini,
  Anthropic, DeepSeek, Mistral, OpenRouter, Groq).
- **Reliable pipeline** – batched segments, retries, automatic fixes and a final report: a single bad answer never
  stops the book. Interrupted jobs resume instantly thanks to the translation memory.
- **Story context & glossary** – narrator, character genders and terminology are fed to the model only when they
  appear in the passage, for correct grammatical agreement and consistent names.
- **Online series lookup (optional)** – the context analysis can also look the series up on AniList, Wikipedia and
  its Fandom wiki: character genders and aliases, official names and world-specific terms, kept only when they
  actually appear in the book.
- **Fix what the report lists** – a side-by-side editor shows original and translation of every flagged segment;
  corrections go straight into the EPUB and are remembered for future translations.
- **Book queue** – add several volumes and let them translate one after another.
- **Chapters told by other characters** *(1.2.0)* – point-of-view headers (`—Miyuki’s Perspective—`, `Side: Kondo`,
  `美雪視点`) are recognised, so female narrators get feminine agreement even when the main narrator is male.
- **Japanese honorifics per book** *(1.2.0)* – keep them (*Tanaka-san*) or adapt them to the target language, from
  the *Story context* page.
- **Checks on the result** *(1.2.0)* – spell check for Italian, English, French, Spanish, Portuguese, German and Dutch,
  and an optional [epubcheck](https://github.com/w3c/epubcheck) validation (if installed) that reports only the errors
  the original did not have.
- **Sessions you can resume** *(1.2.0)* – the running translation is remembered: after closing the
  program or a power cut, **Resume** picks it up where it stopped. An optional time limit suspends the work at the end
  of a batch (and can stop the built-in engine to free the GPU); resuming follows the same steps as a single run (same batches, context and memory keys).
- **Read while it translates** *(1.2.0)* – *Read the translated part…* opens a built-in reader on a preview EPUB with
  what has already been translated and the original text for the rest, without calling the model.
- **Action at the end** *(1.2.0)* – nothing, quit ShioriShift, shut down or put the computer to sleep, after a
  countdown you can cancel.
- **Monitor** *(1.2.0)* – a page with translation statistics (tokens/s, segments per minute, estimated time left,
  retries) and CPU, RAM, GPU, VRAM and temperatures, with charts.
- **Model and engine updates** *(1.2.0)* – checks (also automatically, once a day) whether your GGUF models changed on
  Hugging Face and whether a new llama.cpp or Ollama version is out.
- **Translation-specific models** – TranslateGemma is used with its own official prompt format.
- **Measured speeds** – benchmark your models on your PC instead of relying on estimates.
- **Italian / English interface**, **light / dark / system theme**.

### The name

**ShioriShift** started out as *LocalBook Translator*, a plain description of what the program does. The new name
comes from two words:

- **Shiori** (栞) is Japanese for *bookmark*: the small ribbon or card you leave between the pages to remember where
  you stopped.
- **Shift** is the move from one language to another: the same book, the same pages, in a new language.

The icon brings the two together: an open book with a pink bookmark, where the left page has vertical columns
like Japanese writing and the right page has horizontal lines like Western text.

### Screenshots

| Translate | Models |
|---|---|
| ![Book loaded](docs/screenshots/en/02-book.png) | ![Recommended models](docs/screenshots/en/05-models.png) |
| **Engine** | **Story context** |
| ![Engine](docs/screenshots/en/06-engine.png) | ![Story context](docs/screenshots/en/07-context.png) |
| **Glossary** | **Settings** |
| ![Glossary](docs/screenshots/en/08-glossary.png) | ![Settings](docs/screenshots/en/09-settings.png) |
| **Fix the report** | **Book queue** |
| ![Correction editor](docs/screenshots/en/12-editor.png) | ![Book queue](docs/screenshots/en/13-queue.png) |

<sub>Screenshots taken with the included public-domain demo book (*Alice's Adventures in Wonderland*, chapter I).</sub>

### Quick start

**Ready-made executable** – from the [latest release](https://github.com/LainX84/ShioriShift/releases/latest)
(Windows, Linux, macOS Intel, macOS Apple Silicon). No Python needed.
- *Windows, installer* (`…-windows-x64-setup.exe`): installs ShioriShift for your user (no administrator rights; it can
  also install for all users), with Start menu entry and optional desktop icon. Models, memory, settings and logs live
  in `%LOCALAPPDATA%\ShioriShift`, separate from the program: updating or uninstalling keeps them (the uninstaller
  asks whether to delete them).
- *Windows, portable* (`…-windows-x64.zip`): extract it anywhere (even a USB drive) and start `ShioriShift.exe`; data
  stays in the same folder. To move from the portable version to the installer, copy the `LLM`, `config`, `cache` and
  `epub_context` folders into `%LOCALAPPDATA%\ShioriShift`.
- *Windows SmartScreen*: the executables are not signed, so the first time Windows may show "Windows protected your
  PC": click **More info → Run anyway**.
- *Linux and macOS*: extract the archive and start `ShioriShift`.
- *macOS*: the app is not signed by Apple. The first time, right-click **ShioriShift.app → Open → Open**
  (or run `xattr -dr com.apple.quarantine ShioriShift.app`). Data is stored in `~/Library/Application Support/ShioriShift`.
- *Linux*: if the window does not open, install the Qt XCB libraries (Debian/Ubuntu: `sudo apt install libxcb-cursor0`).

**From source**

1. Install [Python 3.11.4 or newer](https://www.python.org/downloads/) (on Windows tick *“Add python.exe to PATH”*).
2. Double-click **`ShioriShift.pyw`**. The first time it creates a `venv` folder and installs the
   dependencies (a few minutes), then the interface opens. From then on it starts immediately.
3. **Models** → *Install llama.cpp*, then download the model marked **★ Recommended for your PC**.
4. **Translate** → drop an EPUB, choose the languages, press **Start translation**.

The same two last steps apply to the executable.
   The result is saved next to the original as `Title [IT].epub` (plus a `_report.txt` if some segments need a look).

Optional but recommended: **Story context → Analyze the book** before translating. Tick *Also look up the series
online* to let AniList, Wikipedia and the series' Fandom wiki fill in genders and names the first chapters leave
unclear (you can also type the search title or the wiki address yourself).
Try it right away with `example/Alice in Wonderland (demo).epub`.

### Which model?

| Hardware | Suggested model | Notes |
|---|---|---|
| 8 GB GPU + 32 GB RAM | Gemma 4 26B-A4B (MoE) | best quality/speed balance |
| 8 GB GPU + 16 GB RAM | Gemma 4 12B or Qwen 3.5 9B | the 9B fits fully in VRAM |
| 12-16 GB GPU | Gemma 4 26B-A4B / gpt-oss 20B | mostly on GPU |
| 24 GB GPU | Gemma 4 31B | best local quality |
| No GPU | Gemma 4 E4B | slow: consider a cloud API |

The *Models* page computes this on your real hardware. Speeds are estimates until you press *Measure speed* or
translate a book with that model: from then on the measured value is shown. *TranslateGemma 12B* (8 GB GPU) is an
alternative trained only for translation: one segment at a time, without glossary or story context.

### Folder layout

```
ShioriShift/
├── ShioriShift.pyw   ← start here (double-click)
├── app/                       ← source code
├── LLM/                       ← models (.gguf) and llama.cpp engine (_engine/)
├── example/                   ← demo book and story contexts
├── docs/                      ← logo and screenshots
├── config/  cache/  logs/  epub_context/   ← created at first run (settings, memory, logs)
└── README.MD · ARCHITECTURE.md · SPEC.MD · TASKS.md · CHANGELOG.md · CONTRIBUTING.md
```

### Privacy

With the built-in engine, Ollama or LM Studio nothing leaves your computer. With a cloud API the book text is sent
to the provider you choose. API keys are stored locally in `config/secrets.json` (excluded from git) or can be passed
via environment variables `SHIORISHIFT_<SERVICE>_API_KEY`.
The optional online series lookup (off by default) sends only the series title and wiki page names to AniList,
Wikipedia and Fandom, never the text of the book; answers are cached in `cache/web/`.
The update check (at most once a day, can be turned off in *Settings → Updates*) only asks `api.github.com` for the
list of ShioriShift releases; nothing is downloaded or installed automatically.
The model and engine update check (1.2.0; at most once a day, two options in *Settings*) asks Hugging Face for the
file list of the repositories your models come from, `api.github.com` for the latest llama.cpp and Ollama releases,
and, only when you ask from the *Engine* page, the Ollama registry for the model you use with Ollama. It sends no book text, and a new version is downloaded
only when you ask for it.

### Development

```bash
python -m venv venv && venv\Scripts\activate     # Linux/macOS: source venv/bin/activate
pip install -r requirements.txt pytest ruff
pytest                     # automated tests, no model needed
ruff check app             # lint
python "ShioriShift.pyw"
pyinstaller ShioriShift.spec   # executable for the current system in dist/ (Windows: ./build.ps1, with the installer: ./build.ps1 -Installer)
```

GitHub Actions runs the tests on Windows, Linux and macOS for every push and pull request. Pushing a tag such as
`v1.2.0` builds the executables for all four platforms (plus the Windows installer, with Inno Setup) and publishes
them in a GitHub release, with the notes taken from `CHANGELOG.md` (`tools/release_notes.py`).

See [ARCHITECTURE.md](ARCHITECTURE.md), [SPEC.MD](SPEC.MD) and [CONTRIBUTING.md](CONTRIBUTING.md).

### Troubleshooting

- **llama-server exits while loading** – the model does not fit: lower the context (Engine page) or choose a smaller
  model. Full log: `logs/llama-server.log`.
- **Slow** – check on the *Models* page that the mode is “Fully on GPU” or “MoE: GPU + RAM”; update the NVIDIA driver.
- **Segments in the report** – usually formatting tags lost by small models: the text is translated and the
  formatting was fixed automatically.
- **Error 400 with LM Studio** – raise the model “Context Length” in LM Studio to at least 8192.
- **No CPU temperature on the Monitor page (Windows)** – ShioriShift first tries the Windows "Thermal Zone
  Information" counter (no administrator rights needed, but many desktop PCs do not provide it, and on some it is the
  motherboard rather than the CPU: the tooltip of the value shows the source). For a reliable value start
  [LibreHardwareMonitor](https://github.com/LibreHardwareMonitor/LibreHardwareMonitor) as administrator and leave it
  running, or enable *Options → Remote Web Server* (port 8085) in it; OpenHardwareMonitor works too. ShioriShift
  looks for a source again every 5 minutes, so there is no need to restart it. GPU temperature and power come from
  `nvidia-smi` (NVIDIA) or, on Linux, from sysfs (AMD).
- **The computer does not shut down or go to sleep at the end** – the command needs the right permissions: on Linux
  `systemctl` works from a local graphical session (not over SSH without one); on macOS the first shutdown asks for
  permission to control *System Events* (allow it); on Windows another program with unsaved data can block the shutdown,
  and sleep fails if it is disabled in the power settings. On PCs with *Modern Standby* the computer enters that
  state instead of classic sleep and can wake up by itself. If the command fails ShioriShift warns you; the
  translation is saved anyway.
- **Updating a model fails with "file in use"** – stop the built-in engine (or the program using the model) and try
  again: the new file is already downloaded and is reused.
- **Updating Ollama** – ShioriShift only tells you a new version exists: update Ollama with its own installer (or
  the way you installed it), and update its models with `ollama pull <model>`.

<a id="disclaimer"></a>
### Disclaimer

ShioriShift was born as a personal tool: its author wanted to read faster the many Japanese light novels that are
published in English in the United States but not in Italy, bought as ebooks from online stores such as Amazon.

- **Use it only with books you own.** Translate only ebooks you have legally purchased or obtained, and only for
  your own personal reading. Do not share, publish or sell the translated files.
- **No DRM circumvention.** ShioriShift works only on DRM-free EPUB files and refuses to open DRM-protected ones.
  It does not remove, bypass or weaken any DRM or technical protection measure, and it never will. Methods or tools
  to remove proprietary DRM will never be published, discussed or accepted in this project (issues, pull requests or
  discussions asking for them will be closed).
- **Rights.** All rights to the works belong to their respective authors, illustrators, translators, publishers and
  other rights holders. All trademarks belong to their owners. ShioriShift is not affiliated with or endorsed by any
  of them.
- **No warranty.** The program is provided "as is", without warranty of any kind (see sections 15 and 16 of the
  [license](LICENSE)). Machine translations may contain errors. Each user is responsible for complying with the laws
  of their country and with the terms of the store where they bought the book.

### Credits

Created by **[LainX84](https://github.com/LainX84)**. Inference by llama.cpp (MIT), UI with Qt / PySide6 (LGPL).
Models are downloaded from Hugging Face and each one keeps its own license. Spell-check word lists from
[wordfreq](https://github.com/rspeer/wordfreq) (CC BY-SA 4.0).

### License

ShioriShift is free software released under the [GNU General Public License v3.0](LICENSE) (GPL-3.0-or-later):
you can use, study, share and modify it; modified versions you distribute must stay under the same license.

---

<a id="italiano"></a>
## 🇮🇹 Italiano

### Cosa fa

ShioriShift trasforma un EPUB in un EPUB tradotto mantenendo **struttura, immagini, CSS, indice e
formattazione** (corsivi, grassetti, link, ancore) esattamente com'erano. È pensato per funzionare bene con i modelli
che si possono davvero usare a casa, compresi i **modelli MoE** che entrano in una GPU da 8 GB grazie all'offload
degli esperti.

- **Motore integrato** – niente Ollama o LM Studio obbligatori. Il programma scarica la build ufficiale di
  [llama.cpp](https://github.com/ggml-org/llama.cpp) per la tua GPU (CUDA, Vulkan, Metal o CPU) e la gestisce da solo.
- **Modelli da Hugging Face** – i modelli consigliati si scaricano con un clic (download riprendibili), oppure importi
  un file `.gguf` che hai già. Tutto sta nella cartella `LLM/`.
- **Suggerimenti in base all'hardware** – rileva GPU, VRAM, RAM e CPU e stima compatibilità e velocità di ogni modello.
- **Pronto per i MoE** – modelli come *Gemma 4 26B-A4B* o *Qwen 3.6 35B-A3B* tengono gli esperti nella RAM di
  sistema: un modello da 26-35B gira su una GPU da 8 GB con 32 GB di RAM.
- **Altri motori** – Ollama, LM Studio, qualsiasi server OpenAI-compatibile o API cloud (OpenAI, Google Gemini,
  Anthropic, DeepSeek, Mistral, OpenRouter, Groq).
- **Pipeline affidabile** – segmenti a lotti, nuovi tentativi, correzioni automatiche e report finale: una risposta
  sbagliata non ferma mai il libro. I lavori interrotti riprendono all'istante grazie alla memoria di traduzione.
- **Contesto della storia e glossario** – narratore, genere dei personaggi e terminologia vengono passati al modello
  solo quando compaiono nel passaggio, per concordanze corrette e nomi coerenti.
- **Ricerca online della serie (facoltativa)** – l'analisi del contesto può cercare la serie anche su AniList,
  Wikipedia e la sua wiki Fandom: genere e alias dei personaggi, nomi ufficiali e termini del mondo narrativo,
  tenuti solo se compaiono davvero nel libro.
- **Correggi ciò che il report segnala** – un editor affiancato mostra originale e traduzione di ogni segmento
  segnalato; le correzioni finiscono direttamente nell'EPUB e vengono ricordate per le traduzioni future.
- **Coda di libri** – aggiungi più volumi e lasciali tradurre uno dopo l'altro.
- **Capitoli narrati da altri personaggi** *(1.2.0)* – le intestazioni di punto di vista (`—Miyuki’s Perspective—`,
  `Side: Kondo`, `美雪視点`) vengono riconosciute, così le narratrici concordano al femminile anche quando il
  narratore principale è maschio.
- **Onorifici giapponesi per libro** *(1.2.0)* – mantenerli (*Tanaka-san*) o adattarli alla lingua d'arrivo, dalla
  pagina *Contesto della storia*.
- **Controlli sul risultato** *(1.2.0)* – controllo ortografico per italiano, inglese, francese, spagnolo, portoghese,
  tedesco e olandese, e validazione facoltativa con [epubcheck](https://github.com/w3c/epubcheck) (se installato)
  che segnala solo gli errori che l'originale non aveva.
- **Sessioni riprendibili** *(1.2.0)* – la traduzione in corso viene ricordata: dopo la chiusura del
  programma o un'interruzione di corrente, **Riprendi** la fa ripartire da dove si era fermata. Un limite di tempo
  facoltativo sospende il lavoro alla fine di un lotto (e può spegnere il motore integrato per liberare la GPU);
  riprendendo si seguono gli stessi passi di una corsa unica (stessi lotti, contesto e chiavi della memoria).
- **Leggi mentre traduce** *(1.2.0)* – *Leggi la parte tradotta…* apre in un lettore integrato un EPUB di anteprima con
  ciò che è già tradotto e il testo originale per il resto, senza chiamare il modello.
- **Azione al termine** *(1.2.0)* – nessuna, chiudi ShioriShift, spegni o sospendi il computer, dopo un conto alla
  rovescia che si può annullare.
- **Monitor** *(1.2.0)* – una pagina con le statistiche della traduzione (token/s, segmenti al minuto, tempo residuo
  stimato, nuovi tentativi) e CPU, RAM, GPU, VRAM e temperature, con grafici.
- **Aggiornamenti di modelli e motore** *(1.2.0)* – controlla (anche in automatico, una volta al giorno) se i tuoi
  modelli GGUF sono cambiati su Hugging Face e se è uscita una nuova versione di llama.cpp o di Ollama.
- **Modelli specifici per la traduzione** – TranslateGemma viene usato con il suo formato di prompt ufficiale.
- **Velocità misurate** – misura i tuoi modelli sul tuo PC invece di affidarti alle stime.
- **Interfaccia in italiano / inglese**, **tema chiaro / scuro / di sistema**.

### Il nome

**ShioriShift** è nato come *LocalBook Translator*, una semplice descrizione di quello che fa il programma. Il nuovo
nome unisce due parole:

- **Shiori** (栞) in giapponese significa *segnalibro*: il nastrino o il cartoncino che si lascia tra le pagine per
  ricordare dove ci si è fermati.
- **Shift** è il passaggio da una lingua all'altra: lo stesso libro, le stesse pagine, in una nuova lingua.

L'icona mette insieme le due idee: un libro aperto con un segnalibro rosa, dove la pagina sinistra ha colonne
verticali come la scrittura giapponese e quella destra righe orizzontali come un testo occidentale.

### Screenshot

| Traduci | Modelli |
|---|---|
| ![Libro caricato](docs/screenshots/it/02-book.png) | ![Modelli consigliati](docs/screenshots/it/05-models.png) |
| **Traduzione in corso** | **Traduzione completata** |
| ![Avanzamento](docs/screenshots/it/03-progress.png) | ![Completata](docs/screenshots/it/04-done.png) |
| **Motore** | **Contesto storia** |
| ![Motore](docs/screenshots/it/06-engine.png) | ![Contesto](docs/screenshots/it/07-context.png) |
| **Tema chiaro** | **Impostazioni** |
| ![Tema chiaro](docs/screenshots/it/10-light-models.png) | ![Impostazioni](docs/screenshots/it/09-settings.png) |
| **Correzione del report** | **Coda di libri** |
| ![Editor delle correzioni](docs/screenshots/it/12-editor.png) | ![Coda di libri](docs/screenshots/it/13-queue.png) |

<sub>Screenshot realizzati con il libro dimostrativo di pubblico dominio incluso (*Alice nel Paese delle Meraviglie*, capitolo I).</sub>

### Avvio rapido

**Eseguibile pronto** – dall'[ultima release](https://github.com/LainX84/ShioriShift/releases/latest)
(Windows, Linux, macOS Intel, macOS Apple Silicon). Python non serve.
- *Windows, installazione* (`…-windows-x64-setup.exe`): installa ShioriShift per il tuo utente (senza diritti di
  amministratore; si può anche installare per tutti gli utenti), con la voce nel menu Start e l'icona sul desktop
  facoltativa. Modelli, memoria, impostazioni e log stanno in `%LOCALAPPDATA%\ShioriShift`, separati dal programma:
  aggiornando o disinstallando restano (la disinstallazione chiede se eliminarli).
- *Windows, portabile* (`…-windows-x64.zip`): estrailo dove vuoi (anche su una chiavetta) e avvia `ShioriShift.exe`;
  i dati restano nella stessa cartella. Per passare dalla portabile all'installazione copia le cartelle `LLM`,
  `config`, `cache` ed `epub_context` in `%LOCALAPPDATA%\ShioriShift`.
- *SmartScreen di Windows*: gli eseguibili non sono firmati, quindi la prima volta Windows può mostrare «PC protetto
  da Windows»: fai clic su **Ulteriori informazioni → Esegui comunque**.
- *Linux e macOS*: estrai l'archivio e avvia `ShioriShift`.
- *macOS*: l'app non è firmata da Apple. La prima volta fai clic destro su **ShioriShift.app → Apri → Apri**
  (oppure `xattr -dr com.apple.quarantine ShioriShift.app`). I dati stanno in `~/Library/Application Support/ShioriShift`.
- *Linux*: se la finestra non si apre installa le librerie Qt XCB (Debian/Ubuntu: `sudo apt install libxcb-cursor0`).

**Da sorgente**

1. Installa [Python 3.11.4 o superiore](https://www.python.org/downloads/) (su Windows spunta *“Add python.exe to PATH”*).
2. Doppio clic su **`ShioriShift.pyw`**. La prima volta crea la cartella `venv` e installa le dipendenze
   (qualche minuto), poi si apre l'interfaccia. Dalle volte successive parte subito.
3. **Modelli** → *Installa llama.cpp*, poi scarica il modello con l'etichetta **★ Consigliato per il tuo PC**.
4. **Traduci** → trascina un EPUB, scegli le lingue e premi **Avvia traduzione**.

Gli ultimi due passi valgono anche per l'eseguibile.
   Il risultato viene salvato accanto all'originale come `Titolo [IT].epub` (più un `_report.txt` se qualche
   segmento va controllato).

Facoltativo ma consigliato: **Contesto storia → Analizza il libro** prima di tradurre. Spunta *Cerca anche
informazioni online sulla serie* per far completare ad AniList, Wikipedia e alla wiki Fandom della serie i generi e i
nomi che i primi capitoli lasciano in dubbio (puoi anche scrivere tu il titolo da cercare o l'indirizzo della wiki).
Puoi provare subito con `example/Alice in Wonderland (demo).epub`.

### Quale modello scegliere

| Hardware | Modello consigliato | Note |
|---|---|---|
| GPU 8 GB + RAM 32 GB | Gemma 4 26B-A4B (MoE) | miglior equilibrio qualità/velocità |
| GPU 8 GB + RAM 16 GB | Gemma 4 12B o Qwen 3.5 9B | il 9B entra tutto in VRAM |
| GPU 12-16 GB | Gemma 4 26B-A4B / gpt-oss 20B | in gran parte su GPU |
| GPU 24 GB | Gemma 4 31B | massima qualità locale |
| Senza GPU | Gemma 4 E4B | lento: valuta un'API cloud |

La pagina *Modelli* fa il calcolo sul tuo hardware reale. Le velocità sono stime finché non premi *Misura velocità*
o traduci un libro con quel modello: da quel momento viene mostrato il valore misurato. *TranslateGemma 12B*
(GPU da 8 GB) è un'alternativa addestrata solo per tradurre: un segmento alla volta, senza glossario né contesto.

### Struttura delle cartelle

```
ShioriShift/
├── ShioriShift.pyw   ← avvio (doppio clic)
├── app/                       ← codice sorgente
├── LLM/                       ← modelli (.gguf) e motore llama.cpp (_engine/)
├── example/                   ← libro dimostrativo e contesti della storia
├── docs/                      ← logo e screenshot
├── config/  cache/  logs/  epub_context/   ← creati al primo avvio (impostazioni, memoria, log)
└── README.MD · ARCHITECTURE.md · SPEC.MD · TASKS.md · CHANGELOG.md · CONTRIBUTING.md
```

### Privacy

Con il motore integrato, Ollama o LM Studio niente esce dal tuo computer. Con un'API cloud il testo del libro viene
inviato al fornitore scelto. Le chiavi API restano in `config/secrets.json` (escluso da git) oppure nelle variabili
d'ambiente `SHIORISHIFT_<SERVIZIO>_API_KEY`.
La ricerca online della serie (facoltativa, disattivata di serie) invia ad AniList, Wikipedia e Fandom solo il titolo
della serie e i nomi delle pagine della wiki, mai il testo del libro; le risposte restano in cache in `cache/web/`.
La verifica aggiornamenti (al massimo una volta al giorno, disattivabile in *Impostazioni → Aggiornamenti*) chiede
soltanto ad `api.github.com` l'elenco delle release di ShioriShift; nulla viene scaricato o installato da solo.
Il controllo degli aggiornamenti di modelli e motore (1.2.0; al massimo una volta al giorno, due opzioni in
*Impostazioni*) chiede a Hugging Face l'elenco dei file dei repository da cui provengono i tuoi modelli, ad
`api.github.com` le ultime release di llama.cpp e di Ollama e, solo quando lo chiedi dalla pagina *Motore*, al registro di Ollama il modello che usi con Ollama. Non
invia il testo dei libri, e una nuova versione si scarica solo quando lo chiedi tu.

### Sviluppo

```bash
python -m venv venv && venv\Scripts\activate     # Linux/macOS: source venv/bin/activate
pip install -r requirements.txt pytest ruff
pytest                     # test automatici, nessun modello necessario
ruff check app             # controllo del codice
python "ShioriShift.pyw"
pyinstaller ShioriShift.spec   # eseguibile per il sistema in uso in dist/ (Windows: ./build.ps1, con il setup: ./build.ps1 -Installer)
```

GitHub Actions esegue i test su Windows, Linux e macOS a ogni push e pull request. Pubblicando un tag come `v1.2.0`
vengono creati gli eseguibili per le quattro piattaforme (più il setup per Windows, con Inno Setup) e pubblicati in una
release di GitHub, con le note prese da `CHANGELOG.md` (`tools/release_notes.py`).

Vedi [ARCHITECTURE.md](ARCHITECTURE.md), [SPEC.MD](SPEC.MD) e [CONTRIBUTING.md](CONTRIBUTING.md).

### Risoluzione problemi

- **llama-server si chiude durante il caricamento** – il modello non entra in memoria: riduci il contesto (pagina
  Motore) o scegli un modello più piccolo. Log completo: `logs/llama-server.log`.
- **Lento** – controlla nella pagina *Modelli* che la modalità sia “Tutto in GPU” o “MoE: GPU + RAM”; aggiorna il
  driver NVIDIA.
- **Segmenti nel report** – di solito tag di formattazione persi dai modelli piccoli: il testo è tradotto e la
  formattazione è stata corretta automaticamente.
- **Errore 400 con LM Studio** – porta la “Context Length” del modello in LM Studio ad almeno 8192.
- **Nessuna temperatura della CPU nella pagina Monitor (Windows)** – ShioriShift prova prima il contatore «Thermal
  Zone Information» di Windows (non servono i diritti di amministratore, ma molti PC desktop non lo forniscono e su
  alcuni misura la scheda madre invece della CPU: il tooltip del valore indica la fonte). Per un valore affidabile
  avvia [LibreHardwareMonitor](https://github.com/LibreHardwareMonitor/LibreHardwareMonitor) come amministratore e
  lascialo in esecuzione, oppure attiva al suo interno *Opzioni → Remote Web Server* (porta 8085); va bene anche
  OpenHardwareMonitor. ShioriShift cerca di nuovo una fonte ogni 5 minuti, quindi non serve riavviarlo. Temperatura
  e consumo della GPU vengono da `nvidia-smi` (NVIDIA) o, su Linux, da sysfs (AMD).
- **Il computer non si spegne o non si sospende al termine** – il comando richiede i permessi giusti: su Linux
  `systemctl` funziona da una sessione grafica locale (non via SSH senza sessione); su macOS al primo spegnimento il
  sistema chiede il permesso di controllare *System Events* (concedilo); su Windows un altro programma con dati
  non salvati può bloccare lo spegnimento, e la sospensione fallisce se è disattivata nelle opzioni di risparmio
  energia. Sui PC con *Modern Standby* il computer entra in quello stato invece della sospensione classica e può
  risvegliarsi da solo. Se il comando fallisce ShioriShift avvisa; la traduzione è comunque salvata.
- **L'aggiornamento di un modello fallisce con «file in uso»** – ferma il motore integrato (o il programma che usa il
  modello) e riprova: il nuovo file è già scaricato e viene riusato.
- **Aggiornare Ollama** – ShioriShift segnala soltanto che c'è una nuova versione: aggiorna Ollama con il suo
  programma di installazione (o nel modo in cui l'hai installato), e i suoi modelli con `ollama pull <modello>`.

<a id="avvertenze-legali"></a>
### Avvertenze legali

ShioriShift è nato come strumento personale: l'autore voleva leggere più velocemente le molte light novel giapponesi
pubblicate in inglese negli Stati Uniti ma non in Italia, acquistate in formato ebook dagli store online come Amazon.

- **Usalo solo con libri che possiedi.** Traduci soltanto ebook che hai acquistato o ottenuto legalmente, e solo per
  la tua lettura personale. Non condividere, pubblicare o vendere i file tradotti.
- **Nessun aggiramento dei DRM.** ShioriShift funziona solo con EPUB senza DRM e si rifiuta di aprire quelli protetti.
  Non rimuove, non aggira e non indebolisce alcun DRM o misura tecnologica di protezione, e non lo farà mai. Metodi o
  strumenti per rimuovere i DRM proprietari non verranno mai pubblicati, discussi o accettati in questo progetto (le
  issue, le pull request o le discussioni che li chiedono verranno chiuse).
- **Diritti.** Tutti i diritti sulle opere appartengono ai rispettivi autori, illustratori, traduttori, editori e
  altri titolari dei diritti. I marchi appartengono ai rispettivi proprietari. ShioriShift non è affiliato né
  approvato da nessuno di loro.
- **Nessuna garanzia.** Il programma è fornito "così com'è", senza garanzie di alcun tipo (vedi le sezioni 15 e 16
  della [licenza](LICENSE)). Le traduzioni automatiche possono contenere errori. Ogni utente è responsabile del
  rispetto delle leggi del proprio paese e delle condizioni dello store in cui ha acquistato il libro.

### Riconoscimenti

Creato da **[LainX84](https://github.com/LainX84)**. Inferenza con llama.cpp (MIT), interfaccia con Qt / PySide6
(LGPL). I modelli vengono scaricati da Hugging Face e ognuno mantiene la propria licenza. Elenchi di parole del
controllo ortografico da [wordfreq](https://github.com/rspeer/wordfreq) (CC BY-SA 4.0).

### Licenza

ShioriShift è software libero distribuito con la [GNU General Public License v3.0](LICENSE) (GPL-3.0-or-later):
puoi usarlo, studiarlo, condividerlo e modificarlo; le versioni modificate che distribuisci devono mantenere la
stessa licenza.
