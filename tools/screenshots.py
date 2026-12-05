"""Rigenera gli screenshot della documentazione (docs/screenshots/{it,en}).

    python tools/screenshots.py            # tutti
    python tools/screenshots.py --lang it  # una lingua sola

Non serve un modello né una GPU: l'interfaccia viene aperta con una cartella dati temporanea,
il libro dimostrativo di pubblico dominio (Alice, capitolo I), un hardware simulato
(GPU 8 GB, RAM 32 GB) e un motore finto che restituisce traduzioni scritte a mano.
Due segmenti sono volutamente «sbagliati» per mostrare il report e l'editor delle correzioni.
Funziona anche senza schermo (QT_QPA_PLATFORM=offscreen).

Regenerates the documentation screenshots. No model or GPU needed: a temporary data folder,
the public-domain demo book, simulated hardware and a fake engine with hand-written translations.
"""

from __future__ import annotations

import argparse
import json
import os
from pathlib import Path
import re
import shutil
import sys
import tempfile

ROOT = Path(__file__).resolve().parents[1]
DEMO = ROOT / "example" / "Alice in Wonderland (demo).epub"
DEMO_CONTEXT = ROOT / "example" / "Alice in Wonderland (demo)_story_context.json"
OUT = ROOT / "docs" / "screenshots"
SIZE = (1360, 900)
MODEL_DIR = "unsloth__gemma-4-26B-A4B-it-GGUF"
MODEL_FILE = "gemma-4-26B-A4B-it-UD-Q4_K_M.gguf"
TG_DIR = "mradermacher__translategemma-12b-it-GGUF"
TG_FILE = "translategemma-12b-it.Q4_K_M.gguf"

# Traduzioni italiane del capitolo dimostrativo (pubblico dominio), scritte a mano per gli screenshot.
IT = {
    "Cover": "Copertina",
    "Contents": "Indice",
    "Chapter I. Down the Rabbit-Hole": "Capitolo I. Giù nella tana del coniglio",
    "CHAPTER I.<x1/>Down the Rabbit-Hole": "CAPITOLO I.<x1/>Giù nella tana del coniglio",
    "Alice was beginning": "Alice cominciava a sentirsi molto stanca di stare seduta accanto alla sorella sulla riva, senza "
    "niente da fare: una volta o due aveva sbirciato nel libro che la sorella stava leggendo, ma non c'erano figure né "
    "dialoghi, «e a che serve un libro», pensò Alice, «senza figure né dialoghi?»",
    "So she was considering": "Così stava riflettendo tra sé (per quanto le riusciva, perché la giornata calda la rendeva "
    "molto assonnata e intontita) se il piacere di intrecciare una ghirlanda di margherite valesse la fatica di alzarsi a "
    "raccogliere i fiori, quando all'improvviso un Coniglio Bianco dagli occhi rosa le passò di corsa accanto.",
    # volutamente senza <t3>: finisce nel report come «formattazione corretta automaticamente»
    "There was nothing so": "Non c'era niente di <t1>così</t1> straordinario in questo; e ad Alice non sembrò <t2>poi</t2> "
    "tanto strano sentire il Coniglio dire tra sé: «Povero me! Povero me! Farò tardi!» (quando ci ripensò in seguito, le "
    "venne in mente che avrebbe dovuto stupirsene, ma sul momento tutto le era sembrato del tutto naturale); ma quando il "
    "Coniglio tirò fuori un orologio dal taschino del panciotto, lo guardò e riprese a correre, Alice balzò in piedi, "
    "perché le balenò in mente di non aver mai visto un coniglio con un taschino, né con un orologio da tirarne fuori, e, "
    "bruciando di curiosità, attraversò di corsa il prato dietro di lui, appena in tempo per vederlo infilarsi in una "
    "grande tana sotto la siepe.",
    "In another moment": "Un attimo dopo Alice ci si infilò dietro, senza nemmeno chiedersi come avrebbe fatto a uscirne.",
    "The rabbit-hole went": "La tana del coniglio proseguiva dritta come una galleria per un tratto, poi sprofondava "
    "all'improvviso, così all'improvviso che Alice non ebbe il tempo di pensare a fermarsi prima di ritrovarsi a cadere "
    "in un pozzo profondissimo.",
    "Either the well": "O il pozzo era molto profondo, o lei cadeva molto lentamente, perché ebbe tutto il tempo, durante "
    "la discesa, di guardarsi intorno e di chiedersi che cosa sarebbe successo dopo. Prima cercò di guardare in basso per "
    "capire dove stesse andando a finire, ma era troppo buio per vedere qualcosa; poi guardò le pareti del pozzo e notò "
    "che erano piene di credenze e di scaffali; qua e là vide carte geografiche e quadri appesi a dei chiodi.",
    "“Well!” thought Alice": "«Be'!» pensò Alice tra sé, «dopo una caduta come questa, ruzzolare giù per le scale mi "
    "sembrerà niente! Chissà come mi troveranno coraggiosa, a casa! Anzi, non direi niente nemmeno se cadessi dal "
    "tetto!» (E questo era molto probabile.)",
    # volutamente non tradotto: finisce nel report come «non tradotto»
    "Down, down, down.": None,
}
FIX_DOWN = ("Giù, giù, giù. Quella caduta non sarebbe <t1>mai</t1> finita? «Chissà quante miglia ho fatto finora?» disse "
            "ad alta voce. «Devo essere vicina al centro della terra.»")
QUEUE = ["Through the Looking-Glass.epub", "Peter Pan.epub", "The Wonderful Wizard of Oz.epub"]


def italian_for(source: str) -> str:
    for key, value in IT.items():
        if source == key or (len(key) > 12 and source.startswith(key)):
            return source if value is None else value
    return source


def prepare_data(base: Path) -> Path:
    """Cartella dati finta: impostazioni, modelli (file sparsi), motore, contesto, glossario, velocità misurate."""
    data = base / "ShioriShift"
    books = data / "example"
    books.mkdir(parents=True)
    shutil.copy(DEMO, books / DEMO.name)
    shutil.copy(DEMO_CONTEXT, books / DEMO_CONTEXT.name)
    for folder, name, size in ((MODEL_DIR, MODEL_FILE, 16_947_541_728), (TG_DIR, TG_FILE, 7_300_000_000)):
        path = data / "LLM" / folder / name
        path.parent.mkdir(parents=True)
        with open(path, "wb") as fh:  # file sparso: dimensione reale, nessuno spazio occupato
            fh.truncate(size)
    engine = data / "LLM" / "_engine" / "llama.cpp"
    (engine / "b12782").mkdir(parents=True)
    exe = engine / "b12782" / ("llama-server.exe" if sys.platform == "win32" else "llama-server")
    exe.write_bytes(b"")
    (engine / "VERSION").write_text("b12782 (cuda)", encoding="utf-8")
    config = data / "config"
    config.mkdir()
    settings = {
        "theme": "dark", "ui_language": "it", "last_folder": "example",
        "engine": {"provider": "builtin", "model_path": f"LLM/{MODEL_DIR}/{MODEL_FILE}", "context_size": 8192},
        "translation": {"source_language": "en", "target_language": "it", "quality": "quality"},
    }
    (config / "settings.json").write_text(json.dumps(settings, indent=2), encoding="utf-8")
    (config / "benchmarks.json").write_text(json.dumps({MODEL_FILE.lower(): {
        "gen_tps": 21.4, "prompt_tps": 412.0, "translation_tps": 18.9, "measured_at": 1795900000.0,
        "translated_at": 1795900600.0, "context": 8192, "method": "llama-server"}}, indent=2), encoding="utf-8")
    ctx = data / "epub_context"
    ctx.mkdir()
    glossary = [
        {"source": "Alice", "target": "Alice", "locked": True, "note": "nome invariato"},
        {"source": "White Rabbit", "target": "Coniglio Bianco", "locked": True, "note": ""},
        {"source": "Cheshire Cat", "target": "Stregatto", "locked": True, "note": ""},
        {"source": "Queen of Hearts", "target": "Regina di Cuori", "locked": True, "note": ""},
        {"source": "Wonderland", "target": "Paese delle Meraviglie", "locked": True, "note": ""},
    ]
    (config / "glossary.json").write_text(json.dumps(glossary, indent=2, ensure_ascii=False), encoding="utf-8")
    return data


def main() -> int:
    parser = argparse.ArgumentParser(description=__doc__.splitlines()[0])
    parser.add_argument("--lang", choices=["it", "en"], action="append", help="lingua (ripetibile)")
    args = parser.parse_args()
    langs = args.lang or ["it", "en"]

    # cartella dal nome pulito (compare nei campi di testo); se esiste già se ne usa una nuova
    tmp = Path(tempfile.gettempdir()) / "ShioriShift-docs"
    if tmp.exists():
        tmp = Path(tempfile.mkdtemp(prefix="ShioriShift-docs-"))
    data = prepare_data(tmp)
    os.environ["SHIORISHIFT_DATA"] = str(data)
    os.chdir(data)  # percorsi brevi e leggibili nei campi di testo
    sys.path.insert(0, str(ROOT))

    from PySide6.QtCore import QPoint, Qt, QThreadPool
    from PySide6.QtGui import QFont
    from PySide6.QtWidgets import QApplication, QScrollArea

    app = QApplication(sys.argv)
    app.setStyle("Fusion")
    app.setFont(QFont("Segoe UI", 10))

    import app.gui.page_models as page_models
    from app.engine.corrections import Report, report_path_for
    from app.engine.translator import TranslationJob
    from app.epub.book import EpubBook
    from app.gui.editor import CorrectionEditor
    from app.gui.icon import app_icon
    from app.gui.main_window import MainWindow
    from app.gui.state import AppState
    from app.gui.theme import stylesheet
    from app.gui.widgets import human_time
    from app.i18n import set_language
    from app.llm.base import LLMClient
    from app.models.hardware import GPUInfo, HardwareInfo

    hw = HardwareInfo("Windows 11", "AMD Ryzen 7 5700X", 8, 32 * 1024, 24 * 1024,
                      [GPUInfo("NVIDIA GeForce RTX 4060", "nvidia", 8188, "12.8")])
    page_models.detect_hardware = lambda: hw  # niente rilevamento reale
    app.setWindowIcon(app_icon())

    seg_re = re.compile(r'<seg id="(\d+)">(.*?)</seg>', re.DOTALL)

    class DemoClient(LLMClient):
        name = "Motore integrato"
        context_size = 8192

        def describe(self) -> str:
            return f"Motore integrato · {MODEL_FILE}"

        def chat(self, messages, params, cancel=None, on_token=None) -> str:  # noqa: ANN001
            user = messages[-1]["content"]
            part = user.split("Translate into", 1)[-1] if "Translate into" in user else user
            out = [f'<seg id="{i}">{italian_for(text)}</seg>' for i, text in seg_re.findall(part)]
            if on_token:
                for _ in range(40):
                    on_token("x")
            return "\n".join(out)

    def settle(window=None) -> None:  # noqa: ANN001
        for _ in range(6):
            app.processEvents()
        QThreadPool.globalInstance().waitForDone(5000)
        for _ in range(6):
            app.processEvents()

    def scroll(page, where: float) -> None:  # noqa: ANN001
        settle()
        area = page.findChild(QScrollArea)
        if area is not None:
            bar = area.verticalScrollBar()
            bar.setValue(int(bar.maximum() * where))
        settle()

    def reveal(page, widget, margin: int = 24) -> None:  # noqa: ANN001
        """Scorre la pagina finché il widget non è in cima alla vista."""
        settle()
        area = page.findChild(QScrollArea)
        if area is not None:
            y = widget.mapTo(area.widget(), QPoint(0, 0)).y()
            area.verticalScrollBar().setValue(max(0, y - margin))
        settle()

    def shot(widget, lang: str, name: str) -> None:  # noqa: ANN001
        settle()
        target = OUT / lang / f"{name}.png"
        target.parent.mkdir(parents=True, exist_ok=True)
        widget.grab().save(str(target))
        print("✓", target.relative_to(ROOT))

    for lang in langs:
        set_language(lang)
        state = AppState()
        state.settings.ui_language = lang
        state.settings.theme = "dark"
        state.hardware = hw
        state.auto_update_checked = True  # nessuna verifica aggiornamenti durante gli screenshot
        client = DemoClient()
        state.get_client = lambda status=None, c=client: c  # type: ignore[method-assign]
        app.setStyleSheet(stylesheet("dark"))
        win = MainWindow(state)
        win.resize(*SIZE)
        win.setAttribute(Qt.WidgetAttribute.WA_DontShowOnScreen, True)
        win.show()
        state.hardware_changed.emit()
        settle()
        tp = win.pages["translate"]

        shot(win, lang, "01-start")
        book_path = data / "example" / DEMO.name
        state.open_book(book_path)
        state.engine_state = "ready"
        state.engine_status.emit("ready", client.describe())
        settle()
        shot(win, lang, "02-book")

        # --- traduzione vera con il motore finto: avanzamento a metà e risultato finale
        tp.progress_card.show()
        tp._set_running(True)
        import time as _time

        tp._started_at = _time.monotonic() - 74
        captured = {"done": False}

        def on_progress(p, _tp=tp, _lang=lang) -> None:  # noqa: ANN001
            _tp._on_progress(p)
            if not captured["done"] and p.done >= 8 and p.preview_target:
                p.tokens_per_s = 19.6
                p.eta_seconds = 41
                _tp._on_progress(p)
                reveal(_tp, _tp.progress_card, 320)
                shot(win, _lang, "03-progress")
                captured["done"] = True

        out = default_out = data / "example" / f"{DEMO.stem} [{'IT'}].epub"
        job = TranslationJob(EpubBook.open(book_path), client, state.settings.translation, state.memory,
                             state.model_id(), 8192, glossary=state.effective_glossary(), story=state.story,
                             book_key=state.book_key, on_progress=on_progress)
        tp.job = job
        job.prepare()
        result = job.run(default_out)
        result.elapsed = 112.0
        tp._finished(result)
        tp.p_speed.set("18.9 tok/s")
        tp.p_elapsed.set(human_time(result.elapsed))
        tp.prev_src.setPlainText("The rabbit-hole went straight on like a tunnel for some way, and then dipped suddenly down, "
                                 "so suddenly that Alice had not a moment to think about stopping herself before she found "
                                 "herself falling down a very deep well.")
        tp.prev_tgt.setPlainText(IT["The rabbit-hole went"])
        reveal(tp, tp.banner, 140)
        shot(win, lang, "04-done")

        # --- editor delle correzioni
        report = Report.load(report_path_for(out))
        editor = CorrectionEditor(state, report, win)
        editor.resize(1180, 720)
        editor.setAttribute(Qt.WidgetAttribute.WA_DontShowOnScreen, True)
        editor.show()
        down = next(i for i, item in enumerate(report.items) if item.source.startswith("Down, down"))
        editor.items.setCurrentRow(down)
        editor.target.setPlainText(FIX_DOWN)
        shot(editor, lang, "12-editor")
        for item in report.items:
            item.edited = None
        editor.close()

        # --- coda di libri
        tp.queue = [data / "example" / name for name in QUEUE]
        tp._refresh_queue()
        tp.banner.hide()
        tp.progress_card.hide()
        reveal(tp, tp.queue_list.parentWidget(), 300)
        shot(win, lang, "13-queue")
        tp.queue.clear()
        tp._refresh_queue()

        for key, name, where in (("models", "05-models", 0.0), ("engine", "06-engine", 0.0), ("context", "07-context", 0.0),
                                 ("glossary", "08-glossary", 0.0), ("settings", "09-settings", 0.0)):
            win.go(key)
            settle()
            scroll(win.pages[key], where)
            shot(win, lang, name)

        if lang == "it":  # tema chiaro
            app.setStyleSheet(stylesheet("light"))
            win.go("models")
            scroll(win.pages["models"], 0.0)
            shot(win, lang, "10-light-models")
            win.go("translate")
            scroll(tp, 0.0)
            shot(win, lang, "11-light-book")
        win.close()
        settle()

    shutil.rmtree(tmp, ignore_errors=True)
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
