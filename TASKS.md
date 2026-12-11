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

### 1.2.0 — done
- [x] Suspension only at batch boundaries (`suspend_event`, `JobResult.suspended`), active time without pauses, `JobStats`
- [x] Resume equivalent to an uninterrupted run: memory read batch by batch, previous-paragraph context from the position, resumable targeted review, glossary issues rebuilt in the report
- [x] Persistent session state (`config/session.json`) with "interrupted" detection at startup
- [x] Partial preview EPUB from the translation memory (no model calls) and built-in EPUB reader backend
- [x] System monitor backend: CPU, RAM, GPU/VRAM, temperatures, llama-server process
- [x] GGUF model update check against Hugging Face (size / SHA-256, download registry, safe replacement), Ollama model digests
- [x] llama.cpp and Ollama update check, daily scheduling helper
- [x] End-of-job system actions (shut down / sleep) for Windows, Linux and macOS
- [x] Missing English translations of two *Translate* page messages; `Claude outputs/` in `.gitignore`
- [x] Bilingual documentation (README, ARCHITECTURE, CHANGELOG, SPEC)
- [x] Interface: *Resume*, time limit, *Read the translated part…*, action at the end with countdown (*Translate* page)
- [x] Interface: *Monitor* page, update checks in *Models*/*Engine*, new options in *Settings*
- [x] *Translate* page: collapsible / expandable sections (*Translation options*, *Book queue*, *Work session*, *Progress*)
- [x] *Models* page: when the engine is up to date, don't show the "llama.cpp is up to date…" text; at most a small "everything up to date" mark
- [x] *Monitor*: CPU temperature not detected, neither in the *System* tab nor in the monitor below
- [x] *Story context*: if something was added or changed, ask whether to save before switching tab and before closing the program
- [x] Chapter narrator from point-of-view headers (gender agreement for narrators other than the main one), narrator in the memory key, unknown genders in the report
- [x] Italian narrative tense rule (passato remoto + imperfetto) in the prompt and in the review checklist
- [x] Case-sensitive glossary terms (*Match case* column); `dc:description` translated
- [x] Per-book key with the book's fingerprint (volumes with the same file name kept apart), 1.1 files taken over
- [x] Word lists and light morphology for English, French, Spanish, Portuguese, German, Dutch
- [x] Optional epubcheck validation after writing (only errors the original did not have)
- [x] Per-book honorific policy (keep / adapt) in the *Story context* page
- [x] CPU temperature: LibreHardwareMonitor web server without proxy/BOM issues; hint with download link and option to hide it
- [x] Windows installer (Inno Setup) next to the portable build; release notes from the CHANGELOG
- [x] Final review of the whole change set, then release

### Next
- [ ] Word lists and morphology for target languages with heavy inflection (Polish, Russian, Czech, Finnish…)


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

### 1.2.0 — completato
- [x] Sospensione solo ai confini tra i lotti (`suspend_event`, `JobResult.suspended`), tempo attivo senza pause, `JobStats`
- [x] Ripresa equivalente a una corsa senza interruzioni: memoria consultata lotto per lotto, contesto dei paragrafi precedenti calcolato dalla posizione, revisione mirata riprendibile, segnalazioni del glossario ricostruite nel report
- [x] Stato della sessione persistente (`config/session.json`) con riconoscimento delle sessioni «interrotte» all'avvio
- [x] EPUB di anteprima parziale dalla memoria di traduzione (senza chiamare il modello) e motore del lettore EPUB integrato
- [x] Monitor di sistema (parte interna): CPU, RAM, GPU/VRAM, temperature, processo llama-server
- [x] Controllo aggiornamenti dei modelli GGUF su Hugging Face (dimensione / SHA-256, registro dei download, sostituzione sicura), digest dei modelli Ollama
- [x] Controllo aggiornamenti di llama.cpp e Ollama, funzione per la cadenza giornaliera
- [x] Azioni di sistema a fine lavoro (spegnimento / sospensione) per Windows, Linux e macOS
- [x] Traduzioni inglesi mancanti di due messaggi della pagina *Traduci*; `Claude outputs/` nel `.gitignore`
- [x] Documentazione bilingue (README, ARCHITECTURE, CHANGELOG, SPEC)
- [x] Interfaccia: *Riprendi*, limite di tempo, *Leggi la parte tradotta…*, azione al termine con conto alla rovescia (pagina *Traduci*)
- [x] Interfaccia: pagina *Monitor*, controllo aggiornamenti in *Modelli*/*Motore*, nuove opzioni nelle *Impostazioni*
- [x] Pagina *Traduci*: sezioni contraibili / espandibili (*Opzioni di traduzione*, *Coda di libri*, *Sessione di lavoro*, *Avanzamento*)
- [x] Pagina *Modelli*: se il motore è aggiornato non mostrare il testo «llama.cpp è aggiornato…»; al massimo un piccolo segno «tutto aggiornato»
- [x] *Monitor*: la temperatura della CPU non viene rilevata, né nella scheda *Sistema* né nel monitor sottostante
- [x] *Contesto della storia*: se è stato inserito o modificato qualcosa, chiedere se salvare prima di cambiare scheda e prima di chiudere il programma
- [x] Narratore del capitolo dalle intestazioni di punto di vista (concordanza di genere per i narratori diversi dal principale), narratore nella chiave della memoria, generi sconosciuti nel report
- [x] Regola dei tempi narrativi per l'italiano (passato remoto + imperfetto) nel prompt e nella lista di controllo della revisione
- [x] Termini del glossario con le maiuscole esatte (colonna *Maiuscole esatte*); `dc:description` tradotta
- [x] Chiave per libro con l'impronta del libro (volumi con lo stesso nome di file separati), file della 1.1 ripresi
- [x] Elenchi di parole e morfologia leggera per inglese, francese, spagnolo, portoghese, tedesco, olandese
- [x] Validazione facoltativa con epubcheck dopo la scrittura (solo errori che l'originale non aveva)
- [x] Politica sugli onorifici per libro (mantieni / adatta) nella pagina *Contesto della storia*
- [x] Temperatura CPU: server web di LibreHardwareMonitor senza problemi di proxy/BOM; avviso con link e opzione per nasconderla
- [x] Setup per Windows (Inno Setup) accanto alla versione portabile; note di rilascio dal CHANGELOG
- [x] Revisione finale dell'insieme delle modifiche, poi rilascio

### Prossimi passi
- [ ] Elenchi di parole e morfologia per le lingue d'arrivo molto flessive (polacco, russo, ceco, finlandese…)
