# Roadmap

[English](#english) · [Italiano](#italiano)

<a id="english"></a>
## 🇬🇧 English

### 1.0.0 — done
- [x] EPUB engine: OPF/spine reading, archive copy on save, language update
- [x] XHTML segmentation with short inline tags and tolerant rebuild
- [x] Batched pipeline with validation, retries, batch splitting and final report
- [x] Translation memory and automatic resume
- [x] Built-in llama.cpp engine with automatic download (CUDA/Vulkan/Metal/CPU)
- [x] MoE support with expert offloading
- [x] Hardware detection and recommended models
- [x] Hugging Face download/search, `.gguf` import into `LLM/` with recognition
- [x] Providers: Ollama (native `num_ctx`), LM Studio, OpenAI-compatible, cloud APIs
- [x] Story context with automatic analysis, global and per-book glossary
- [x] Italian/English UI, system/light/dark theme, single `.pyw` launcher with first-run setup
- [x] Bilingual documentation and screenshots
- [x] Side-by-side editor to fix the segments listed in the report
- [x] Queue to translate several books in a row
- [x] Optional translation of the book title in the metadata
- [x] Support for translation-specific models (e.g. TranslateGemma) with their prompt format
- [x] Measured speed benchmark per model (instead of estimates)
- [x] Paths stored relative to the program folder; output folder option

### 1.1.0 — done
- [x] Glossary compliance check with targeted retries; glossary-aware translation memory
- [x] Series glossary shared by all volumes
- [x] Typography normalization to the original's style
- [x] Translation credit on the copyright page and in the OPF
- [x] Side-by-side review export (HTML/CSV) with the automatic checks
- [x] Spell check of the translation with targeted model review of the flagged paragraphs
- [x] Update check against GitHub Releases (startup, daily, with skip/beta options)
- [x] Japanese sources: any XHTML encoding, ruby, glossary and characters in kanji/kana, Hepburn names, honorifics, corner quotes
- [x] Robustness: truncated answers, malformed XHTML, rate limits and connection drops, fatal API errors, context budget per batch
- [x] Safe downloads (SHA-256, resumable with If-Range) and atomic settings/API key storage

### Next
- [ ] Per-book key that tells apart volumes with the same file name (today only the story context is protected)
- [ ] Word lists for other target languages (`tools/build_wordlist.py`) and their morphology rules
- [ ] epubcheck validation after writing (optional, if installed)
- [ ] Per-book honorific policy (keep / adapt) in the UI


---

<a id="italiano"></a>
## 🇮🇹 Italiano

### 1.0.0 — completato
- [x] Motore EPUB: lettura OPF/spine, copia dell'archivio al salvataggio, aggiornamento lingua
- [x] Segmentazione XHTML con tag inline brevi e ricostruzione tollerante
- [x] Pipeline a lotti con validazione, nuovi tentativi, divisione dei lotti e report finale
- [x] Memoria di traduzione e ripresa automatica
- [x] Motore llama.cpp integrato con download automatico (CUDA/Vulkan/Metal/CPU)
- [x] Supporto MoE con offload degli esperti
- [x] Rilevamento hardware e modelli consigliati
- [x] Download/ricerca su Hugging Face, importazione `.gguf` in `LLM/` con riconoscimento
- [x] Provider: Ollama (`num_ctx` nativo), LM Studio, OpenAI-compatibile, API cloud
- [x] Contesto della storia con analisi automatica, glossario globale e per libro
- [x] Interfaccia italiano/inglese, tema sistema/chiaro/scuro, avvio unico `.pyw` con configurazione al primo lancio
- [x] Documentazione bilingue e screenshot
- [x] Editor affiancato per correggere i segmenti elencati nel report
- [x] Coda per tradurre più libri di seguito
- [x] Traduzione facoltativa del titolo nei metadati
- [x] Supporto ai modelli specifici per traduzione (es. TranslateGemma) con il loro formato di prompt
- [x] Benchmark di velocità misurato per modello (al posto delle stime)
- [x] Percorsi salvati relativi alla cartella del programma; scelta della cartella di destinazione

### 1.1.0 — completato
- [x] Controllo del rispetto del glossario con nuovi tentativi mirati; memoria di traduzione legata al glossario
- [x] Glossario della serie condiviso da tutti i volumi
- [x] Uniformazione tipografica allo stile dell'originale
- [x] Credito della traduzione nella pagina del copyright e nell'OPF
- [x] Esportazione affiancata per la revisione (HTML/CSV) con i controlli automatici
- [x] Controllo ortografico della traduzione con revisione mirata del modello sui paragrafi segnalati
- [x] Verifica aggiornamenti sulle Release GitHub (all'avvio, una volta al giorno, con opzioni ignora/beta)
- [x] Sorgenti giapponesi: XHTML in qualsiasi codifica, ruby, glossario e personaggi in kanji/kana, nomi in Hepburn, onorifici, virgolette ad angolo
- [x] Robustezza: risposte troncate, XHTML malformato, limiti di frequenza e connessioni interrotte, errori fatali delle API, budget di contesto per lotto
- [x] Download sicuri (SHA-256, ripresa con If-Range) e salvataggio atomico di impostazioni e chiavi API

### Prossimi passi
- [ ] Chiave per libro che distingua volumi con lo stesso nome di file (oggi è protetto solo il contesto della storia)
- [ ] Elenchi di parole per altre lingue di arrivo (`tools/build_wordlist.py`) e relative regole morfologiche
- [ ] Validazione con epubcheck dopo la scrittura (facoltativa, se installato)
- [ ] Politica degli onorifici per libro (mantenere / adattare) nell'interfaccia
