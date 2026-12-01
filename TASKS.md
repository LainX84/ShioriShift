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

### Next
- [x] Glossary compliance check with targeted retries; glossary-aware translation memory
- [x] Series glossary shared by all volumes
- [x] Typography normalization to the original's style
- [x] Translation credit on the copyright page and in the OPF
- [ ] Per-book key that tells apart volumes with the same file name (today only the story context is protected)
- [ ] Side-by-side review export (HTML/CSV) with the automatic checks
- [ ] epubcheck validation after writing (optional, if installed)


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

### Prossimi passi
- [x] Controllo del rispetto del glossario con nuovi tentativi mirati; memoria di traduzione legata al glossario
- [x] Glossario della serie condiviso da tutti i volumi
- [x] Uniformazione tipografica allo stile dell'originale
- [x] Credito della traduzione nella pagina del copyright e nell'OPF
- [ ] Chiave per libro che distingua volumi con lo stesso nome di file (oggi è protetto solo il contesto della storia)
- [ ] Esportazione affiancata per la revisione (HTML/CSV) con i controlli automatici
- [ ] Validazione con epubcheck dopo la scrittura (facoltativa, se installato)
