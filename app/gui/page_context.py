from __future__ import annotations

from PySide6.QtWidgets import (
    QAbstractItemView,
    QComboBox,
    QFormLayout,
    QHBoxLayout,
    QHeaderView,
    QLineEdit,
    QPlainTextEdit,
    QTableWidget,
    QTableWidgetItem,
)

from app.engine.glossary import GlossaryTerm
from app.engine.languages import find_language
from app.engine.story_context import Character, StoryContext, analyze_story
from app.engine.translator import sample_text
from app.gui.state import AppState
from app.i18n import t
from app.gui.widgets import Banner, Card, Page, button, label, run_task

GENDER_LABELS = {"female": "Femminile", "male": "Maschile", "unknown": "Non specificato"}
POV_LABELS = {"first_person": "Prima persona", "third_person": "Terza persona", "mixed": "Mista", "unknown": "Non specificato"}


def _combo(options: dict[str, str]) -> QComboBox:
    c = QComboBox()
    for k, v in options.items():
        c.addItem(t(v), k)
    return c


class ContextPage(Page):
    def __init__(self, state: AppState) -> None:
        super().__init__(t("Contesto della storia"), t("Narratore, genere dei personaggi e termini ricorrenti: aiutano il modello a usare le concordanze giuste (es. «sono stata» vs «sono stato»)."))
        self.state = state

        self.empty = Banner()
        self.add(self.empty)

        self.analyze_card = Card(t("Analisi automatica"), t("Il modello legge l'inizio del libro e compila i campi. Controlla e correggi il risultato."))
        row = QHBoxLayout()
        self.analyze_btn = button(t("✨ Analizza il libro"), "primary", self.analyze)
        row.addWidget(self.analyze_btn)
        self.analyze_status = label("", "muted")
        row.addWidget(self.analyze_status, 1)
        self.analyze_card.add_layout(row)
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
        form.addRow(t("Note di stile"), self.style)
        narr.add_layout(form)
        self.add(narr)

        chars = Card(t("Personaggi"), t("Gli alias (soprannomi, nome breve) separati da virgola."))
        self.chars = QTableWidget(0, 4)
        self.chars.setHorizontalHeaderLabels([t("Nome"), t("Alias"), t("Genere"), t("Nota")])
        self.chars.horizontalHeader().setSectionResizeMode(QHeaderView.ResizeMode.Stretch)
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
    def reload(self) -> None:
        has_book = self.state.book is not None
        if not has_book:
            self.empty.show_message(t("Apri un libro nella sezione «Traduci» per modificarne il contesto."), "info")
        else:
            self.empty.hide()
        self.analyze_btn.setEnabled(has_book)
        ctx = self.state.story or StoryContext(title=self.state.book.metadata.title if self.state.book else "")
        self.pov.setCurrentIndex(max(0, self.pov.findData(ctx.point_of_view)))
        self.narrator.setText(ctx.narrator)
        self.narrator_gender.setCurrentIndex(max(0, self.narrator_gender.findData(ctx.narrator_gender)))
        self.style.setPlainText(ctx.style_notes)
        self.chars.setRowCount(0)
        for c in ctx.characters:
            self._add_char(c)
        self.terms.setRowCount(0)
        for k, v in ctx.terms.items():
            self._add_term(k, v)

    def _add_char(self, c: Character) -> None:
        row = self.chars.rowCount()
        self.chars.insertRow(row)
        self.chars.setItem(row, 0, QTableWidgetItem(c.name))
        self.chars.setItem(row, 1, QTableWidgetItem(", ".join(c.aliases)))
        g = _combo(GENDER_LABELS)
        g.setCurrentIndex(max(0, g.findData(c.gender)))
        self.chars.setCellWidget(row, 2, g)
        self.chars.setItem(row, 3, QTableWidgetItem(c.note))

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
            chars.append(Character(
                name=name,
                aliases=[a.strip() for a in self._text(self.chars, r, 1).split(",") if a.strip()],
                gender=combo.currentData() if isinstance(combo, QComboBox) else "unknown",
                note=self._text(self.chars, r, 3),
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

    # --------------------------------------------------------------- analyze
    def analyze(self) -> None:
        book = self.state.book
        if book is None:
            return
        self.analyze_btn.setEnabled(False)
        self.analyze_status.setText(t("Avvio del motore e lettura dei primi capitoli…"))
        tgt = find_language(self.state.settings.translation.target_language).english

        def work() -> StoryContext:
            client = self.state.get_client()
            ctx_tokens = client.context_size or self.state.settings.engine.context_size
            text = sample_text(book, max_tokens=max(1500, int(ctx_tokens * 0.55)))
            return analyze_story(client, book.metadata.title, text, tgt)

        def done(ctx: object) -> None:
            self.analyze_btn.setEnabled(True)
            self.analyze_status.setText(t("Analisi completata: controlla i dati e premi «Salva contesto»."))
            assert isinstance(ctx, StoryContext)
            self.state.story = ctx
            self.reload()

        def fail(msg: str) -> None:
            self.analyze_btn.setEnabled(True)
            self.analyze_status.setText("")
            self.banner.show_message(t("Analisi non riuscita: {msg}", msg=msg), "danger")

        run_task(work, on_done=done, on_error=fail)
