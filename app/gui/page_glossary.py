from __future__ import annotations

from pathlib import Path

from PySide6.QtCore import Qt
from PySide6.QtWidgets import (
    QAbstractItemView,
    QFileDialog,
    QHBoxLayout,
    QHeaderView,
    QLineEdit,
    QTableWidget,
    QTableWidgetItem,
)

from app.engine.glossary import Glossary, GlossaryTerm
from app.gui.state import AppState
from app.i18n import t
from app.gui.widgets import Banner, Card, Page, SegmentedControl, button, label


class GlossaryPage(Page):
    def __init__(self, state: AppState) -> None:
        super().__init__(t("Glossario"), t("Termini da tradurre sempre allo stesso modo. Per lasciare un nome invariato scrivi la stessa parola in entrambe le colonne."))
        self.state = state
        self.scope = "global"
        self._loading = False

        card = Card()
        top = QHBoxLayout()
        self.scope_ctl = SegmentedControl({"global": t("Globale (tutti i libri)"), "series": t("Serie (tutti i volumi)"),
                                           "book": t("Solo questo libro")})
        self.scope_ctl.set_value("global")
        self.scope_ctl.changed.connect(self._scope_changed)
        top.addWidget(self.scope_ctl)
        top.addStretch(1)
        self.filter = QLineEdit()
        self.filter.setPlaceholderText(t("Filtra…"))
        self.filter.setMaximumWidth(240)
        self.filter.textChanged.connect(self._apply_filter)
        top.addWidget(self.filter)
        card.add_layout(top)
        self.scope_hint = label("", "faint", wrap=True)
        card.add(self.scope_hint)

        self.table = QTableWidget(0, 4)
        self.table.setHorizontalHeaderLabels([t("Originale"), t("Traduzione"), t("Nota"), t("Maiuscole esatte")])
        header = self.table.horizontalHeader()
        header.setSectionResizeMode(QHeaderView.ResizeMode.Stretch)
        header.setSectionResizeMode(3, QHeaderView.ResizeMode.ResizeToContents)
        self.table.horizontalHeaderItem(3).setToolTip(t(
            "Il termine vale solo scritto esattamente così: «Senior» come appellativo, ma non «my senior»."))
        self.table.verticalHeader().hide()
        self.table.setAlternatingRowColors(True)
        self.table.setSelectionBehavior(QAbstractItemView.SelectionBehavior.SelectRows)
        self.table.setMinimumHeight(420)
        self.table.itemChanged.connect(self._changed)
        card.add(self.table)

        actions = QHBoxLayout()
        actions.addWidget(button(t("+ Aggiungi termine"), "primary", self.add_row))
        actions.addWidget(button(t("Rimuovi selezionati"), "danger", self.remove_rows))
        actions.addStretch(1)
        actions.addWidget(button(t("Importa (JSON/CSV)…"), None, self.import_terms))
        actions.addWidget(button(t("Esporta…"), None, self.export_terms))
        card.add_layout(actions)
        self.add(card)
        self.banner = Banner()
        self.add(self.banner)
        self.finish()
        state.glossary_changed.connect(self.reload)
        state.book_changed.connect(self.reload)
        self.reload()

    def _current(self) -> Glossary:
        if self.scope == "series":
            return self.state.series_glossary
        return self.state.global_glossary if self.scope == "global" else self.state.book_glossary

    def _store(self, terms: list[GlossaryTerm]) -> None:
        if self.scope == "global":
            self.state.save_global_glossary(terms)
        elif self.scope == "series":
            self.state.save_series_glossary(terms)
        else:
            self.state.save_book_glossary(terms)

    def _scope_changed(self, scope: str) -> None:
        if scope in ("book", "series") and self.state.book is None:
            self.scope_ctl.set_value("global")
            self.banner.show_message(t("Apri prima un libro nella sezione «Traduci»."), "warning")
            return
        self.scope = scope
        self.reload()

    def reload(self) -> None:
        if self.scope in ("book", "series") and self.state.book is None:
            self.scope = "global"
            self.scope_ctl.set_value("global")
        if self.scope == "global":
            hint = t("Valido per ogni traduzione.")
        elif self.scope == "series":
            hint = t("Valido per tutti i volumi della serie «{series}». Ha la precedenza sul glossario globale.",
                     series=self.state.series_key)
        else:
            hint = t("Valido solo per «{title}». Ha la precedenza sui glossari della serie e globale.",
                     title=self.state.book.metadata.title or self.state.book_key)  # type: ignore[union-attr]
        self.scope_hint.setText(hint)
        self._loading = True
        terms = self._current().terms
        self.table.setRowCount(len(terms))
        for row, term in enumerate(terms):
            self.table.setItem(row, 0, QTableWidgetItem(term.source))
            self.table.setItem(row, 1, QTableWidgetItem(term.target))
            self.table.setItem(row, 2, QTableWidgetItem(term.note))
            self.table.setItem(row, 3, self._case_item(term.match_case))
        self._loading = False
        self._apply_filter()

    @staticmethod
    def _case_item(checked: bool) -> QTableWidgetItem:
        """Casella «Maiuscole esatte» (colonna 3)."""
        item = QTableWidgetItem("")
        item.setFlags(Qt.ItemFlag.ItemIsUserCheckable | Qt.ItemFlag.ItemIsEnabled | Qt.ItemFlag.ItemIsSelectable)
        item.setCheckState(Qt.CheckState.Checked if checked else Qt.CheckState.Unchecked)
        return item

    def _collect(self) -> list[GlossaryTerm]:
        out = []
        for row in range(self.table.rowCount()):
            cells = [self.table.item(row, c) for c in range(3)]
            src, tgt, note = [(c.text().strip() if c else "") for c in cells]
            case = self.table.item(row, 3)
            match_case = case is not None and case.checkState() == Qt.CheckState.Checked
            if src and tgt:
                out.append(GlossaryTerm(src, tgt, True, note, match_case))
        return out

    def _save(self) -> None:
        terms = self._collect()
        self.state.glossary_changed.disconnect(self.reload)
        try:
            self._store(terms)
        finally:
            self.state.glossary_changed.connect(self.reload)

    def _changed(self, *_: object) -> None:
        if not self._loading:
            self._save()

    def add_row(self) -> None:
        self._loading = True
        row = self.table.rowCount()
        self.table.insertRow(row)
        for c in range(3):
            self.table.setItem(row, c, QTableWidgetItem(""))
        self.table.setItem(row, 3, self._case_item(False))
        self._loading = False
        self.table.setCurrentCell(row, 0)
        self.table.editItem(self.table.item(row, 0))

    def remove_rows(self) -> None:
        rows = sorted({i.row() for i in self.table.selectedIndexes()}, reverse=True)
        for r in rows:
            self.table.removeRow(r)
        self._save()

    def _apply_filter(self) -> None:
        q = self.filter.text().strip().lower()
        for row in range(self.table.rowCount()):
            text = " ".join((self.table.item(row, c).text() if self.table.item(row, c) else "") for c in range(3)).lower()
            self.table.setRowHidden(row, bool(q) and q not in text)

    def import_terms(self) -> None:
        path, _ = QFileDialog.getOpenFileName(self, t("Importa glossario"), "", t("Glossario (*.json *.csv *.tsv *.txt)"))
        if not path:
            return
        g = Glossary(self._current().terms)
        try:
            n = g.import_file(Path(path))
        except Exception as exc:  # noqa: BLE001
            self.banner.show_message(t("Importazione non riuscita: {exc}", exc=exc), "danger")
            return
        self._store(g.terms)
        self.banner.show_message(t("Importati {n} termini.", n=n), "success")

    def export_terms(self) -> None:
        path, _ = QFileDialog.getSaveFileName(self, t("Esporta glossario"), "glossario.json", t("JSON (*.json)"))
        if path:
            Glossary(self._collect()).save(Path(path))
            self.banner.show_message(t("Glossario esportato in {path}", path=path), "success")
