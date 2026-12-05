# Specification / Specifica — ShioriShift 1.1.0

[English](#english) · [Italiano](#italiano)

<a id="english"></a>
## 🇬🇧 English

### Goal
Desktop application that translates EPUB books with LLMs, primarily running locally on consumer hardware
(8-16 GB GPUs), producing an EPUB that is structurally identical to the original.

### Functional requirements
1. **Input/output** – EPUB 2 and 3. Output saved as `<name> [<LANG>].epub` next to the source (configurable).
   Images, CSS, fonts, metadata and navigation are copied unchanged; only text documents and the language code change.
2. **Text extraction** – leaf block elements are translated as segments; `script`, `style`, `svg`, `math`, `code`,
   `pre` are never translated; for `ruby` the base text is translated and the readings (`rt`/`rp`) are dropped. Documents in any encoding are read and written as UTF-8; malformed markup is repaired and reported. Head `<title>` and NCX `navLabel` texts are translated (NCX optional).
3. **Inline formatting** – represented as `<tN>…</tN>` / `<xN/>`; all original attributes are restored.
   A broken tag sequence must never abort the job: lenient rebuild + report entry.
4. **Batching** – segments of the same document are grouped by token budget
   (token budget from the real prompt of each batch, capped by the quality preset: fast 1400, balanced 900, quality 550 tokens); a batch whose prompt and expected output do not fit the context is split before sending.
5. **Validation** – empty output or output without letters, truncated answers, leftover markers, tag mismatch, length ratio outside 0.35-3.2, untranslated text (also Japanese/CJK echoes). Authentication/not-found errors (401/403/404) and 5 identical consecutive errors stop the job without writing the EPUB.
   Recovery order: split batch → single-segment retries (temperature +0.15 each) → lenient tags → original text.
   After the whole book: spell check against a word list of the target language (optional targeted model review of
   the flagged segments). A side-by-side review (HTML/CSV) repeats all automatic checks on any pair of EPUBs.
6. **Resume** – each accepted segment is stored in the translation memory keyed by
   (prompt version, languages, model id, quality, source text). Restarting a job reuses it.
7. **Glossary** – global (`config/glossary.json`) and per book (`epub_context/<book>_glossary.json`); whole-word matching with English plural/genitive and Japanese honorific suffixes (case-sensitive for capitalized terms, substring matching for CJK terms); only terms present in the batch go into the prompt.
8. **Story context** – narrator, gender, point of view, characters with aliases, suggested terms, style notes.
   Loaded from `epub_context/<book>_story_context.json`, then `<epub folder>/<book>_story_context.json`, then
   `epub_context/series/<series>_story_context.json`. Ambiguous name tokens are never used as keys.
9. **Engines** – built-in llama.cpp, Ollama (native API with `num_ctx`), LM Studio, OpenAI-compatible, cloud APIs
   (OpenAI, Gemini, Anthropic, DeepSeek, Mistral, OpenRouter, Groq, custom).
10. **Models** – hardware detection, curated catalog with fit/speed estimation, Hugging Face search and resumable
    download into `LLM/`, import of local `.gguf` (copy, move or use in place) with catalog recognition.
11. **UI** – pages: Translate, Models, Engine, Glossary, Story context, Settings, Log. Italian and English;
    theme system/light/dark. Single launcher `ShioriShift.pyw` at the project root.

### Non-functional requirements
- Python ≥ 3.11.4, dependencies: PySide6, lxml, requests, psutil.
- No compilation needed on Windows (official llama.cpp binaries).
- All UI strings go through `t()`; tests fail if an English translation is missing.
- Tests run without any model (fake LLM / fake HTTP server).

---

<a id="italiano"></a>
## 🇮🇹 Italiano

### Obiettivo
Applicazione desktop che traduce libri EPUB con LLM, principalmente in locale su hardware consumer (GPU da 8-16 GB),
producendo un EPUB strutturalmente identico all'originale.

### Requisiti funzionali
1. **Ingresso/uscita** – EPUB 2 e 3. Uscita salvata come `<nome> [<LINGUA>].epub` accanto all'originale
   (modificabile). Immagini, CSS, font, metadati e navigazione vengono copiati invariati; cambiano solo i documenti di
   testo e il codice lingua.
2. **Estrazione del testo** – i blocchi foglia vengono tradotti come segmenti; `script`, `style`, `svg`, `math`,
   `code`, `pre` non vengono mai tradotti; per `ruby` si traduce il testo base e le letture (`rt`/`rp`) vengono tolte. I documenti in qualsiasi codifica vengono letti e scritti in UTF-8; il markup malformato viene riparato e segnalato. Si traducono anche il `<title>` dell'head e le etichette
   `navLabel` dell'NCX (facoltativo).
3. **Formattazione inline** – rappresentata con `<tN>…</tN>` / `<xN/>`; tutti gli attributi originali vengono
   ripristinati. Una sequenza di tag rovinata non deve mai interrompere il lavoro: ricostruzione tollerante + voce nel report.
4. **Lotti** – i segmenti dello stesso documento sono raggruppati per budget di token
   (budget calcolato sul prompt reale di ogni lotto, limitato dal profilo: veloce 1400, bilanciata 900, qualità 550 token); un lotto il cui prompt e la cui risposta prevista non entrano nel contesto viene diviso prima dell'invio.
5. **Validazione** – risposta vuota o senza lettere, risposte troncate, marcatori residui, tag non corrispondenti,
   rapporto di lunghezza fuori da 0,35-3,2, testo non tradotto (anche eco giapponese/CJK). Errori di autenticazione o
   risorsa inesistente (401/403/404) e 5 errori identici consecutivi fermano il lavoro senza scrivere l'EPUB. Ordine di recupero: divisione del lotto → nuovi tentativi sul singolo segmento
   (temperatura +0,15 ogni volta) → tag tolleranti → testo originale.
   A libro finito: controllo ortografico su un elenco di parole della lingua di arrivo (revisione mirata facoltativa
   dei segmenti segnalati con il modello). La revisione affiancata (HTML/CSV) ripete tutti i controlli su qualsiasi
   coppia di EPUB.
6. **Ripresa** – ogni segmento accettato viene salvato nella memoria di traduzione con chiave
   (versione prompt, lingue, id modello, qualità, testo sorgente). Riavviando, viene riutilizzato.
7. **Glossario** – globale (`config/glossary.json`) e per libro (`epub_context/<libro>_glossary.json`); match a parole
   intere con plurale/genitivo inglese e onorifici giapponesi (rispettando le maiuscole per i termini con l'iniziale
   maiuscola, come sottostringa per i termini CJK); nel prompt solo i termini presenti nel lotto.
8. **Contesto della storia** – narratore, genere, punto di vista, personaggi con alias, termini suggeriti, note di stile.
   Caricato da `epub_context/<libro>_story_context.json`, poi `<cartella dell'epub>/<libro>_story_context.json`, poi
   `epub_context/series/<serie>_story_context.json`. I nomi ambigui non vengono mai usati come chiave.
9. **Motori** – llama.cpp integrato, Ollama (API nativa con `num_ctx`), LM Studio, OpenAI-compatibile, API cloud
   (OpenAI, Gemini, Anthropic, DeepSeek, Mistral, OpenRouter, Groq, personalizzato).
10. **Modelli** – rilevamento hardware, catalogo con stima di compatibilità/velocità, ricerca e download riprendibile da
    Hugging Face in `LLM/`, importazione di `.gguf` locali (copia, sposta o usa sul posto) con riconoscimento nel catalogo.
11. **Interfaccia** – pagine: Traduci, Modelli, Motore, Glossario, Contesto storia, Impostazioni, Log. Italiano e
    inglese; tema sistema/chiaro/scuro. Un solo file di avvio `ShioriShift.pyw` nella radice del progetto.

### Requisiti non funzionali
- Python ≥ 3.11.4, dipendenze: PySide6, lxml, requests, psutil.
- Nessuna compilazione necessaria su Windows (binari ufficiali di llama.cpp).
- Tutte le stringhe dell'interfaccia passano da `t()`; i test falliscono se manca una traduzione inglese.
- I test girano senza alcun modello (LLM finto / server HTTP finto).
