from __future__ import annotations

from PySide6.QtCore import Qt
from PySide6.QtWidgets import (
    QAbstractItemView,
    QCheckBox,
    QComboBox,
    QFormLayout,
    QHBoxLayout,
    QHeaderView,
    QLineEdit,
    QMessageBox,
    QPlainTextEdit,
    QTableWidget,
    QTableWidgetItem,
    QVBoxLayout,
    QWidget,
)

from app.engine.glossary import GlossaryTerm
from app.engine.languages import find_language
from app.engine.story_context import Character, StoryContext, analyze_story
from app.engine.translator import full_text, sample_text
from app.engine.web_context import WebLookup, WebReference, apply_reference, clean_title
from app.paths import cache_dir
from app.gui.state import AppState
from app.i18n import t
from app.gui.widgets import Banner, Card, Page, button, label, run_task

GENDER_LABELS = {"female": "Femminile", "male": "Maschile", "unknown": "Non specificato"}
POV_LABELS = {"first_person": "Prima persona", "third_person": "Terza persona", "mixed": "Mista", "unknown": "Non specificato"}
HONORIFIC_LABELS = {"keep": "Mantieni (Tanaka-san, Yuki-senpai)", "adapt": "Adatta alla lingua d'arrivo (Tanaka, il professore)"}


def _combo(options: dict[str, str]) -> QComboBox:
    c = QComboBox()
    for k, v in options.items():
        c.addItem(t(v), k)
    return c


class ContextPage(Page):
    def __init__(self, state: AppState) -> None:
        super().__init__(t("Contesto della storia"), t("Narratore, genere dei personaggi e termini ricorrenti: aiutano il modello a usare le concordanze giuste (es. «sono stata» vs «sono stato»)."))
        self.state = state
        self._baseline: tuple | None = None  # campi come sono stati caricati/salvati: per riconoscere le modifiche
        self._unsaved_result = False  # analisi o dati online applicati ma non ancora salvati

        self.empty = Banner()
        self.add(self.empty)

        self.analyze_card = Card(t("Analisi automatica"), t("Il modello legge l'inizio del libro e compila i campi. Controlla e correggi il risultato."))
        row = QHBoxLayout()
        self.analyze_btn = button(t("✨ Analizza il libro"), "primary", self.analyze)
        row.addWidget(self.analyze_btn)
        self.analyze_status = label("", "muted")
        row.addWidget(self.analyze_status, 1)
        self.analyze_card.add_layout(row)

        self.web = QCheckBox(t("Cerca anche informazioni online sulla serie (AniList, Wikipedia, wiki Fandom)"))
        self.web.setChecked(state.settings.translation.web_lookup)
        self.web.toggled.connect(self._web_toggled)
        self.analyze_card.add(self.web)
        self.web_box = QWidget()
        web_lay = QVBoxLayout(self.web_box)
        web_lay.setContentsMargins(0, 0, 0, 0)
        web_lay.setSpacing(8)
        wform = QFormLayout()
        wform.setHorizontalSpacing(18)
        wform.setVerticalSpacing(8)
        self.search_title = QLineEdit()
        self.wiki_url = QLineEdit()
        self.wiki_url.setPlaceholderText(t("es. https://nome-serie.fandom.com (vuoto = ricerca automatica)"))
        wform.addRow(t("Titolo da cercare"), self.search_title)
        wform.addRow(t("Wiki Fandom"), self.wiki_url)
        web_lay.addLayout(wform)
        web_lay.addWidget(label(t("Viene inviato solo il titolo della serie, mai il testo del libro. I dati trovati sono suggerimenti: personaggi e termini che non compaiono nel libro vengono scartati, i dati inseriti a mano hanno la precedenza."), "muted", wrap=True))
        wrow = QHBoxLayout()
        self.web_btn = button(t("🌐 Completa solo dai dati online"), None, self.web_fill)
        self.web_btn.setToolTip(t("Aggiunge personaggi, generi e alias trovati online senza usare il modello."))
        wrow.addWidget(self.web_btn)
        wrow.addStretch(1)
        web_lay.addLayout(wrow)
        self.analyze_card.add(self.web_box)
        self.web_box.setVisible(self.web.isChecked())
        self.add(self.analyze_card)

        narr = Card(t("Narrazione"))
        form = QFormLayout()
        form.setHorizontalSpacing(18)
        form.setVerticalSpacing(10)
        self.pov = _combo(POV_LABELS)
        self.narrator = QLineEdit()
        self.narrator.setPlaceholderText(t("Nome del narratore (se in prima persona)"))
        self.narrator_gender = _combo(GENDER_LABELS)
        self.style = QPlainTextEdit()
        self.style.setPlaceholderText(t("Note di stile: tono, registro, come rendere gli onorifici (-san, -sama), ecc."))
        self.style.setFixedHeight(80)
        form.addRow(t("Punto di vista"), self.pov)
        form.addRow(t("Narratore"), self.narrator)
        form.addRow(t("Genere del narratore"), self.narrator_gender)
        self.honorifics = _combo(HONORIFIC_LABELS)
        self.honorifics.setToolTip(t("Vale per gli onorifici giapponesi (-san, -kun, -chan, -sama, -senpai, -sensei…), anche "
                                     "nelle traduzioni inglesi che li conservano. Le istruzioni aggiuntive e il glossario "
                                     "hanno la precedenza."))
        form.addRow(t("Note di stile"), self.style)
        form.addRow(t("Onorifici giapponesi"), self.honorifics)
        narr.add_layout(form)
        self.add(narr)

        chars = Card(t("Personaggi"), t("Gli alias (soprannomi, nome breve) separati da virgola."))
        self.chars = QTableWidget(0, 5)
        self.chars.setHorizontalHeaderLabels([t("Nome"), t("Alias"), t("Genere"), t("Nota"), t("Fonte")])
        self.chars.horizontalHeader().setSectionResizeMode(QHeaderView.ResizeMode.Stretch)
        self.chars.horizontalHeader().setSectionResizeMode(4, QHeaderView.ResizeMode.ResizeToContents)
        self.chars.verticalHeader().hide()
        self.chars.setSelectionBehavior(QAbstractItemView.SelectionBehavior.SelectRows)
        self.chars.setMinimumHeight(260)
        chars.add(self.chars)
        crow = QHBoxLayout()
        crow.addWidget(button(t("+ Personaggio"), None, lambda: self._add_char(Character(""))))
        crow.addWidget(button(t("Rimuovi selezionati"), "danger", lambda: self._remove(self.chars)))
        crow.addStretch(1)
        chars.add_layout(crow)
        self.add(chars)

        terms = Card(t("Termini suggeriti"), t("Usati come glossario a bassa priorità. Puoi copiarli nel glossario del libro per renderli vincolanti."))
        self.terms = QTableWidget(0, 2)
        self.terms.setHorizontalHeaderLabels([t("Originale"), t("Traduzione")])
        self.terms.horizontalHeader().setSectionResizeMode(QHeaderView.ResizeMode.Stretch)
        self.terms.verticalHeader().hide()
        self.terms.setSelectionBehavior(QAbstractItemView.SelectionBehavior.SelectRows)
        self.terms.setMinimumHeight(200)
        terms.add(self.terms)
        trow = QHBoxLayout()
        trow.addWidget(button(t("+ Termine"), None, lambda: self._add_term("", "")))
        trow.addWidget(button(t("Rimuovi selezionati"), "danger", lambda: self._remove(self.terms)))
        trow.addWidget(button(t("Copia nel glossario del libro"), None, self.copy_to_glossary))
        trow.addStretch(1)
        terms.add_layout(trow)
        self.add(terms)

        save_row = QHBoxLayout()
        save_row.addStretch(1)
        save_row.addWidget(button(t("Salva contesto"), "primary", self.save, size="lg"))
        self.content.addLayout(save_row)
        self.banner = Banner()
        self.add(self.banner)
        self.finish()

        state.book_changed.connect(self.reload)
        state.context_changed.connect(self.reload)
        self.reload()

    # ------------------------------------------------------------------ load
    def reload(self, keep_baseline: bool = False) -> None:
        has_book = self.state.book is not None
        if not has_book:
            self.empty.show_message(t("Apri un libro nella sezione «Traduci» per modificarne il contesto."), "info")
        else:
            self.empty.hide()
        self.analyze_btn.setEnabled(has_book)
        self.web_btn.setEnabled(has_book)
        ctx = self.state.story or StoryContext(title=self.state.book.metadata.title if self.state.book else "")
        self.search_title.setText(ctx.search_title)
        self.search_title.setPlaceholderText(self._default_search_title() or t("Titolo della serie"))
        self.wiki_url.setText(ctx.wiki_url)
        self.pov.setCurrentIndex(max(0, self.pov.findData(ctx.point_of_view)))
        self.narrator.setText(ctx.narrator)
        self.narrator_gender.setCurrentIndex(max(0, self.narrator_gender.findData(ctx.narrator_gender)))
        self.style.setPlainText(ctx.style_notes)
        self.honorifics.setCurrentIndex(max(0, self.honorifics.findData(ctx.honorifics)))
        self.chars.setRowCount(0)
        for c in ctx.characters:
            self._add_char(c)
        self.terms.setRowCount(0)
        for k, v in ctx.terms.items():
            self._add_term(k, v)
        if not keep_baseline:
            self._baseline = self._snapshot()
            self._unsaved_result = False

    # -------------------------------------------------------- modifiche non salvate
    def _snapshot(self) -> tuple:
        """I campi modificabili, normalizzati: due snapshot uguali = nessuna modifica."""
        ctx = self.collect()
        chars = tuple((c.name, tuple(c.aliases), c.gender, c.note) for c in ctx.characters)
        return (ctx.point_of_view, ctx.narrator, ctx.narrator_gender, ctx.style_notes, ctx.honorifics, ctx.search_title,
                ctx.wiki_url,
                chars, tuple(sorted(ctx.terms.items())))

    def is_dirty(self) -> bool:
        """True se ci sono modifiche (a mano, da analisi o dati online) non ancora salvate."""
        if self.state.book is None:
            return False
        return self._unsaved_result or self._snapshot() != self._baseline

    def discard_changes(self) -> None:
        """Torna al contesto salvato su disco."""
        self.state.reload_story()  # context_changed → reload(): ricarica i campi e lo snapshot

    def _ask_unsaved(self) -> str:
        """"save", "discard" o "cancel". Sostituibile nei test."""
        box = QMessageBox(self)
        box.setIcon(QMessageBox.Icon.Question)
        box.setWindowTitle(t("Contesto della storia"))
        box.setText(t("Il contesto della storia ha modifiche non salvate. Vuoi salvarle?"))
        save = box.addButton(t("Salva"), QMessageBox.ButtonRole.AcceptRole)
        discard = box.addButton(t("Non salvare"), QMessageBox.ButtonRole.DestructiveRole)
        cancel = box.addButton(t("Annulla"), QMessageBox.ButtonRole.RejectRole)
        box.setDefaultButton(save)
        box.setEscapeButton(cancel)
        box.exec()
        clicked = box.clickedButton()
        return "save" if clicked is save else "discard" if clicked is discard else "cancel"

    def confirm_leave(self) -> bool:
        """Prima di cambiare scheda o chiudere: chiede se salvare. False = l'utente ha annullato."""
        if not self.is_dirty():
            return True
        choice = self._ask_unsaved()
        if choice == "save":
            self.save()
            return True
        if choice == "discard":
            self.discard_changes()
            return True
        return False

    def _add_char(self, c: Character) -> None:
        row = self.chars.rowCount()
        self.chars.insertRow(row)
        self.chars.setItem(row, 0, QTableWidgetItem(c.name))
        self.chars.setItem(row, 1, QTableWidgetItem(", ".join(c.aliases)))
        g = _combo(GENDER_LABELS)
        g.setCurrentIndex(max(0, g.findData(c.gender)))
        self.chars.setCellWidget(row, 2, g)
        self.chars.setItem(row, 3, QTableWidgetItem(c.note))
        src = QTableWidgetItem(c.source or t("libro"))
        src.setFlags(src.flags() & ~Qt.ItemFlag.ItemIsEditable)
        src.setData(Qt.ItemDataRole.UserRole, c.source)
        self.chars.setItem(row, 4, src)

    def _add_term(self, src: str, tgt: str) -> None:
        row = self.terms.rowCount()
        self.terms.insertRow(row)
        self.terms.setItem(row, 0, QTableWidgetItem(src))
        self.terms.setItem(row, 1, QTableWidgetItem(tgt))

    @staticmethod
    def _remove(table: QTableWidget) -> None:
        for r in sorted({i.row() for i in table.selectedIndexes()}, reverse=True):
            table.removeRow(r)

    def _text(self, table: QTableWidget, row: int, col: int) -> str:
        item = table.item(row, col)
        return item.text().strip() if item else ""

    def collect(self) -> StoryContext:
        chars = []
        for r in range(self.chars.rowCount()):
            name = self._text(self.chars, r, 0)
            if not name:
                continue
            combo = self.chars.cellWidget(r, 2)
            src = self.chars.item(r, 4)
            chars.append(Character(
                name=name,
                aliases=[a.strip() for a in self._text(self.chars, r, 1).split(",") if a.strip()],
                gender=combo.currentData() if isinstance(combo, QComboBox) else "unknown",
                note=self._text(self.chars, r, 3),
                source=str(src.data(Qt.ItemDataRole.UserRole) or "") if src else "",
            ))
        terms = {}
        for r in range(self.terms.rowCount()):
            k, v = self._text(self.terms, r, 0), self._text(self.terms, r, 1)
            if k and v:
                terms[k] = v
        old = self.state.story
        return StoryContext(
            title=(self.state.book.metadata.title if self.state.book else "") or (old.title if old else ""),
            narrator=self.narrator.text().strip(),
            narrator_gender=self.narrator_gender.currentData(),
            point_of_view=self.pov.currentData(),
            characters=chars,
            terms=terms,
            style_notes=self.style.toPlainText().strip(),
            summary=old.summary if old else "",
            honorifics=self.honorifics.currentData() or "keep",
            search_title=self.search_title.text().strip(),
            wiki_url=self.wiki_url.text().strip(),
            web_sources=list(old.web_sources) if old else [],
        )

    def save(self) -> None:
        if self.state.book is None:
            self.banner.show_message(t("Nessun libro aperto."), "warning")
            return
        self.state.save_story(self.collect())
        self.banner.show_message(t("Contesto salvato (anche per gli altri volumi della stessa serie)."), "success")

    def copy_to_glossary(self) -> None:
        if self.state.book is None:
            return
        ctx = self.collect()
        terms = [*self.state.book_glossary.terms, *(GlossaryTerm(k, v) for k, v in ctx.terms.items())]
        self.state.save_book_glossary(terms)
        self.banner.show_message(t("{n} termini copiati nel glossario del libro.", n=len(ctx.terms)), "success")

    # ------------------------------------------------------------------- web
    def _web_toggled(self, on: bool) -> None:
        self.web_box.setVisible(on)
        self.state.settings.translation.web_lookup = on
        self.state.save_settings()

    def _default_search_title(self) -> str:
        book = self.state.book
        if book is None:
            return ""
        return clean_title(book.metadata.series or book.metadata.title or book.path.stem)

    def _web_query(self) -> tuple[str, str, str]:
        """(titolo, wiki, lingua di destinazione) letti dall'interfaccia: chiamare nel thread principale."""
        title = self.search_title.text().strip() or self._default_search_title()
        return title, self.wiki_url.text().strip(), self.state.settings.translation.target_language

    @staticmethod
    def _lookup(query: tuple[str, str, str], book_text: str, report) -> WebReference:  # noqa: ANN001 - da thread secondario
        """Ricerca online filtrata sui personaggi/termini presenti nel libro."""
        title, wiki, tgt = query
        report(t("Ricerca online di «{title}»…", title=title))
        lookup = WebLookup(cache_dir=cache_dir() / "web")
        ref = lookup.gather(title, tgt, book_text, wiki_url=wiki,
                            status=lambda m: report(t("Ricerca online: {source}", source=m)))
        return ref.filtered(book_text)

    def _web_summary(self, ref: WebReference) -> str:
        if ref.is_empty:
            return t("Nessuna informazione trovata online: prova a correggere il titolo da cercare o a indicare la wiki.")
        return t("Trovati online: {chars} personaggi e {terms} termini presenti nel libro.",
                 chars=len(ref.characters), terms=len(ref.terms))

    def web_fill(self) -> None:
        book = self.state.book
        if book is None:
            return
        self.web_btn.setEnabled(False)
        self.analyze_btn.setEnabled(False)
        base = self.collect()
        query = self._web_query()

        def work(report) -> tuple[StoryContext, WebReference, int, int]:  # noqa: ANN001
            report(t("Lettura del libro…"))
            book_text = full_text(book)
            ref = self._lookup(query, book_text, report)
            ctx, added, completed = apply_reference(base, ref)
            return ctx, ref, added, completed

        def done(result: object) -> None:
            ctx, ref, added, completed = result  # type: ignore[misc]
            self.web_btn.setEnabled(True)
            self.analyze_btn.setEnabled(True)
            self.state.story = ctx
            self.reload(keep_baseline=True)
            self._unsaved_result = True
            self.analyze_status.setText(
                self._web_summary(ref) + " " + t("{added} personaggi aggiunti, {completed} completati. Controlla e premi «Salva contesto».",
                                                 added=added, completed=completed))

        def fail(msg: str) -> None:
            self.web_btn.setEnabled(True)
            self.analyze_btn.setEnabled(True)
            self.analyze_status.setText("")
            self.banner.show_message(t("Ricerca online non riuscita: {msg}", msg=msg), "danger")

        run_task(work, on_done=done, on_error=fail, on_progress=lambda m: self.analyze_status.setText(str(m)))

    # --------------------------------------------------------------- analyze
    def analyze(self) -> None:
        book = self.state.book
        if book is None:
            return
        self.analyze_btn.setEnabled(False)
        self.web_btn.setEnabled(False)
        self.analyze_status.setText(t("Avvio del motore e lettura dei primi capitoli…"))
        tgt = find_language(self.state.settings.translation.target_language).english
        use_web = self.web.isChecked()
        keep = self.collect()  # campi della ricerca online, da conservare
        query = self._web_query()

        def work(report) -> tuple[StoryContext, str]:  # noqa: ANN001
            ref: WebReference | None = None
            note = ""
            if use_web:
                try:
                    ref = self._lookup(query, full_text(book), report)
                    note = self._web_summary(ref)
                except Exception as exc:  # noqa: BLE001 - la ricerca online non deve bloccare l'analisi
                    note = t("Ricerca online non riuscita: {msg}", msg=str(exc)[:120])
            report(t("Avvio del motore e lettura dei primi capitoli…"))
            client = self.state.get_client()
            ctx_tokens = client.context_size or self.state.settings.engine.context_size
            reference = ""
            share = 0.55
            if ref is not None and not ref.is_empty:
                reference = ref.render(tgt, max_chars=int(ctx_tokens * 0.15 * 3.5))
                share = 0.42
            report(t("Analisi del libro con il modello…"))
            text = sample_text(book, max_tokens=max(1500, int(ctx_tokens * share)))
            ctx = analyze_story(client, book.metadata.title, text, tgt, reference=reference)
            if ref is not None:
                ctx, _added, _completed = apply_reference(ctx, ref)
            ctx.search_title, ctx.wiki_url = keep.search_title, keep.wiki_url
            ctx.honorifics = keep.honorifics  # scelta dell'utente, non del modello
            return ctx, note

        def done(result: object) -> None:
            ctx, note = result  # type: ignore[misc]
            self.analyze_btn.setEnabled(True)
            self.web_btn.setEnabled(True)
            assert isinstance(ctx, StoryContext)
            self.state.story = ctx
            self.reload(keep_baseline=True)
            self._unsaved_result = True
            self.analyze_status.setText(" ".join(x for x in (note, t("Analisi completata: controlla i dati e premi «Salva contesto».")) if x))

        def fail(msg: str) -> None:
            self.analyze_btn.setEnabled(True)
            self.web_btn.setEnabled(True)
            self.analyze_status.setText("")
            self.banner.show_message(t("Analisi non riuscita: {msg}", msg=msg), "danger")

        run_task(work, on_done=done, on_error=fail, on_progress=lambda m: self.analyze_status.setText(str(m)))
