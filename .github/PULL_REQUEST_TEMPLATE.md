## What / Cosa
<!-- What does this change and why? Link the issue: "Closes #123". -->
<!-- Cosa cambia e perché? Collega la issue: "Closes #123". -->

## How it was tested / Come è stato provato
<!-- Book, engine and model used, or "tests only". / Libro, motore e modello usati, oppure "solo test". -->

## Checklist
- [ ] `pytest` passes / passa
- [ ] `ruff check app tools` is clean / è pulito
- [ ] New UI strings use `t()` and have an English entry in `app/i18n_en.py` / Le nuove stringhe usano `t()` e hanno la traduzione inglese
- [ ] Tests added or updated for changes in `epub/`, `engine/`, `llm/`, `models/` / Test aggiunti o aggiornati
- [ ] README, ARCHITECTURE, CHANGELOG updated in both languages, if needed / Documentazione aggiornata in entrambe le lingue, se serve
- [ ] Screenshots refreshed with `python tools/screenshots.py`, if the UI changed visibly / Screenshot rigenerati, se l'interfaccia è cambiata
- [ ] No models, `config/`, copyrighted EPUBs or API keys included / Nessun modello, `config/`, EPUB protetti o chiavi API inclusi
- [ ] Nothing that removes or bypasses DRM / Niente che rimuova o aggiri i DRM
