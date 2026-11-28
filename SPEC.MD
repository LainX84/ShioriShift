# Specification / Specifica — ShioriShift 1.0.0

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
   `pre`, `ruby` are never translated. Head `<title>` and NCX `navLabel` texts are translated (NCX optional).
3. **Inline formatting** – represented as `<tN>…</tN>` / `<xN/>`; all original attributes are restored.
   A broken tag sequence must never abort the job: lenient rebuild + report entry.
4. **Batching** – segments of the same document are grouped by token budget
   (`(context − 1100) / 2.6`, capped by the quality preset: fast 1400, balanced 900, quality 550 tokens).
5. **Validation** – empty output, leftover markers, tag mismatch, length ratio outside 0.35-3.2, untranslated text.
   Recovery order: split batch → single-segment retries (temperature +0.15 each) → lenient tags → original text.
6. **Resume** – each accepted segment is stored in the translation memory keyed by
   (prompt version, languages, model id, quality, source text). Restarting a job reuses it.
7. **Glossary** – global (`config/glossary.json`) and per book (`epub_context/<book>_glossary.json`); whole-word,
   case-insensitive matching with English plural/genitive; only terms present in the batch go into the prompt.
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
- Python ≥ 3.11, dependencies: PySide6, lxml, requests, psutil.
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
   `code`, `pre`, `ruby` non vengono mai tradotti. Si traducono anche il `<title>` dell'head e le etichette
   `navLabel` dell'NCX (facoltativo).
3. **Formattazione inline** – rappresentata con `<tN>…</tN>` / `<xN/>`; tutti gli attributi originali vengono
   ripristinati. Una sequenza di tag rovinata non deve mai interrompere il lavoro: ricostruzione tollerante + voce nel report.
4. **Lotti** – i segmenti dello stesso documento sono raggruppati per budget di token
   (`(contesto − 1100) / 2,6`, limitato dal profilo: veloce 1400, bilanciata 900, qualità 550 token).
5. **Validazione** – risposta vuota, marcatori residui, tag non corrispondenti, rapporto di lunghezza fuori da
   0,35-3,2, testo non tradotto. Ordine di recupero: divisione del lotto → nuovi tentativi sul singolo segmento
   (temperatura +0,15 ogni volta) → tag tolleranti → testo originale.
6. **Ripresa** – ogni segmento accettato viene salvato nella memoria di traduzione con chiave
   (versione prompt, lingue, id modello, qualità, testo sorgente). Riavviando, viene riutilizzato.
7. **Glossario** – globale (`config/glossary.json`) e per libro (`epub_context/<libro>_glossary.json`); match a parole
   intere, senza distinzione di maiuscole, con plurale/genitivo inglese; nel prompt solo i termini presenti nel lotto.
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
- Python ≥ 3.11, dipendenze: PySide6, lxml, requests, psutil.
- Nessuna compilazione necessaria su Windows (binari ufficiali di llama.cpp).
- Tutte le stringhe dell'interfaccia passano da `t()`; i test falliscono se manca una traduzione inglese.
- I test girano senza alcun modello (LLM finto / server HTTP finto).
