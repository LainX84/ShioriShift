# Security / Sicurezza

## 🇬🇧 English

Please **do not open a public issue** for security problems (for example API keys exposed by the program, unsafe
handling of downloaded files or EPUB content). Use
[Report a vulnerability](https://github.com/LainX84/ShioriShift/security/advisories/new) instead: only the maintainer
can see it. You will get an answer as soon as possible; fixes are released for the latest version only.

| Version | Supported |
|---|---|
| 1.1.x | ✅ |
| 1.0.x | ❌ (update to 1.1) |

What ShioriShift already does to keep you safe:
- API keys are stored only in `config/secrets.json` (written atomically, readable only by your user where the system
  allows it) and never written to logs or reports.
- Downloads are verified: SHA-256 of llama.cpp archives and of Hugging Face model files when the server provides it;
  archives are extracted with the safe `data` filter.
- EPUB files are never extracted to disk; XML is parsed without resolving external entities; the HTML review export
  escapes all book text.
- The text of the book is treated as content to translate, never as instructions for the model.
- Nothing is uploaded except what you send to the AI service you configured (the series title, if you enable the online
  lookup; the update check only asks GitHub for the latest release, without personal data).

## 🇮🇹 Italiano

Per i problemi di sicurezza **non aprire una issue pubblica** (per esempio chiavi API esposte dal programma,
gestione non sicura dei file scaricati o del contenuto degli EPUB). Usa invece
[Report a vulnerability](https://github.com/LainX84/ShioriShift/security/advisories/new): la segnalazione è visibile
solo al manutentore. Riceverai una risposta il prima possibile; le correzioni escono solo per l'ultima versione.

| Versione | Supportata |
|---|---|
| 1.1.x | ✅ |
| 1.0.x | ❌ (aggiorna alla 1.1) |

Cosa fa già ShioriShift per la tua sicurezza:
- Le chiavi API sono salvate solo in `config/secrets.json` (scritto in modo atomico, leggibile solo dal tuo utente dove
  il sistema lo consente) e non finiscono mai nei log o nei report.
- I download vengono verificati: SHA-256 degli archivi di llama.cpp e dei modelli di Hugging Face quando il server lo
  fornisce; gli archivi vengono estratti con il filtro sicuro `data`.
- Gli EPUB non vengono mai estratti su disco; l'XML viene letto senza risolvere entità esterne; l'export HTML di
  revisione applica l'escape a tutto il testo del libro.
- Il testo del libro viene trattato come contenuto da tradurre, mai come istruzioni per il modello.
- Non viene inviato nulla oltre a ciò che mandi al servizio di AI che hai configurato (il titolo della serie, se attivi la ricerca
  online; la verifica aggiornamenti chiede a GitHub solo l'ultima release, senza dati personali).
