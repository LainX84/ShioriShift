# Changelog

[English](#english) · [Italiano](#italiano)

<a id="english"></a>
## 🇬🇧 English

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

