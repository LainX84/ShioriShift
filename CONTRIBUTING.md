# Contributing / Contribuire

[English](#english) · [Italiano](#italiano)

<a id="english"></a>
## 🇬🇧 English

Thanks for your interest! Issues and pull requests are welcome.

### Setup
```bash
git clone https://github.com/LainX84/ShioriShift.git
cd ShioriShift
python -m venv venv && venv\Scripts\activate      # Linux/macOS: source venv/bin/activate
pip install -r requirements.txt pytest ruff
pytest
python "ShioriShift.pyw"
```

### Guidelines
- Python ≥ 3.11, type hints, `pathlib`, `logging`; keep `ruff check app` clean.
- Keep layers separate: `epub/` (format), `engine/` (translation logic), `llm/` (providers, no UI),
  `models/` (hardware, catalog, downloads), `gui/` (presentation only).
- **Every UI string goes through `t()`** (source text in Italian) and needs an English entry in `app/i18n_en.py`;
  `app/tests/test_i18n.py` fails otherwise. Do not call `t()` at module import time.
- Never let a single bad model answer abort a whole book: add a recovery path and a report entry instead.
- Add or update tests in `app/tests/` for every change to `epub/`, `engine/`, `llm/` or `models/`;
  tests must not need a real model or network access.
- Do not commit models, `config/`, `cache/`, `logs/` or copyrighted EPUBs (see `.gitignore`).
- **No DRM.** Contributions that remove, bypass or help to bypass DRM or other protection measures will not be
  accepted, and the topic is not open for discussion. Test files must be public-domain or self-made EPUBs.

### Documentation
When behaviour changes, update both the English and Italian sections of
`README.MD`, `ARCHITECTURE.md`, `SPEC.MD`, `TASKS.md` and `CHANGELOG.md`.
If the UI changes visibly, refresh the screenshots with `python tools/screenshots.py` (no model needed).

### License
By contributing you agree that your contribution is released under the project license, GPL-3.0-or-later.

### Adding a model to the catalog
Edit `CATALOG` in `app/models/catalog.py`: repositories in order of preference, quantization patterns, estimated size,
total/active parameters, dense part size (for MoE), KV cache per 1K tokens, indicative quality, notes (in Italian,
with the English translation in `i18n_en.py`).

---

<a id="italiano"></a>
## 🇮🇹 Italiano

Grazie per l'interesse! Segnalazioni e pull request sono benvenute.

### Preparazione
```bash
git clone https://github.com/LainX84/ShioriShift.git
cd ShioriShift
python -m venv venv && venv\Scripts\activate      # Linux/macOS: source venv/bin/activate
pip install -r requirements.txt pytest ruff
pytest
python "ShioriShift.pyw"
```

### Linee guida
- Python ≥ 3.11, type hint, `pathlib`, `logging`; `ruff check app` deve restare pulito.
- Livelli separati: `epub/` (formato), `engine/` (logica di traduzione), `llm/` (provider, niente UI),
  `models/` (hardware, catalogo, download), `gui/` (solo presentazione).
- **Ogni stringa dell'interfaccia passa da `t()`** (testo sorgente in italiano) e richiede la voce inglese in
  `app/i18n_en.py`; altrimenti `app/tests/test_i18n.py` fallisce. Non chiamare `t()` durante l'import dei moduli.
- Una singola risposta sbagliata del modello non deve mai interrompere un libro: aggiungi un percorso di recupero e una
  voce nel report.
- Aggiungi o aggiorna i test in `app/tests/` per ogni modifica a `epub/`, `engine/`, `llm/` o `models/`;
  i test non devono richiedere un modello reale né la rete.
- Non caricare modelli, `config/`, `cache/`, `logs/` o EPUB protetti da copyright (vedi `.gitignore`).
- **Niente DRM.** Non verranno accettati contributi che rimuovono, aggirano o aiutano ad aggirare DRM o altre misure
  di protezione, e l'argomento non è aperto alla discussione. I file di prova devono essere EPUB di pubblico dominio
  o creati da te.

### Documentazione
Quando cambia il comportamento, aggiorna sia la sezione inglese sia quella italiana di
`README.MD`, `ARCHITECTURE.md`, `SPEC.MD`, `TASKS.md` e `CHANGELOG.md`.
Se l'interfaccia cambia in modo visibile, rigenera gli screenshot con `python tools/screenshots.py` (non serve un modello).

### Licenza
Contribuendo accetti che il tuo contributo sia distribuito con la licenza del progetto, GPL-3.0-or-later.

### Aggiungere un modello al catalogo
Modifica `CATALOG` in `app/models/catalog.py`: repository in ordine di preferenza, pattern di quantizzazione, dimensione
stimata, parametri totali/attivi, dimensione della parte densa (per i MoE), cache KV ogni 1K token, qualità indicativa,
note (in italiano, con la traduzione inglese in `i18n_en.py`).
