"""Normalizzazione tipografica deterministica del testo tradotto.

I modelli mescolano virgolette dritte e curve, «caporali», "..." e "…", trattini spaziati e no,
e a volte dimenticano la virgoletta di chiusura. Qui lo stile viene ricavato dal libro originale
(lo stile dominante) e applicato a ogni segmento tradotto con regole fisse, senza chiedere nulla
al modello. I tag <tN>/<xN/> non contengono virgolette né puntini, quindi le regole non li toccano.
"""

from __future__ import annotations

from collections.abc import Iterable
from dataclasses import dataclass
import re

_TAG_RE = re.compile(r"</?[tx]\d+/?>")
_LEADING_TAGS = re.compile(r"^(?:\s*<[tx]\d+/?>)*")
_TRAILING_TAGS = re.compile(r"(?:</?[tx]\d+/?>\s*)*$")
_OPENERS = set("([{—–-/“‘'«") | {" "}


@dataclass(frozen=True, slots=True)
class TypographyStyle:
    double_quotes: str | None = None  # "curly" (“ ”) | "guillemets" (« ») | "straight" (") | None = non toccare
    ellipsis: str | None = None  # "…" | "..." | None
    apostrophe: str | None = None  # "’" | "'" | None
    spaced_dash: bool | None = None  # trattino lungo con spazi (" — ") o attaccato ("—"); None = non toccare
    japanese_quotes: bool = False  # l'originale usa 「」/『』: «……» diventa «…»

    @property
    def active(self) -> bool:
        return any(v is not None for v in (self.double_quotes, self.ellipsis, self.apostrophe, self.spaced_dash))


# Virgolette di destinazione quando l'originale usa quelle giapponesi 「」 (che nessuna lingua
# europea usa): scelta standard della lingua d'arrivo. «guillemets» = « » con 『』 → “ ”;
# «curly» = “ ” con 『』 → ‘ ’. Il tedesco userebbe „ “, che qui non è uno stile disponibile:
# si ripiega su “ ” (sempre accettabile). Lingua d'arrivo sconosciuta: “ ”.
TARGET_QUOTES = {
    "it": "guillemets", "fr": "guillemets", "es": "guillemets", "pt": "guillemets", "ru": "guillemets",
    "uk": "guillemets", "no": "guillemets", "en": "curly", "pt-br": "curly", "de": "curly", "nl": "curly",
}


def detect_style(texts: Iterable[str], min_count: int = 5, target: str = "") -> TypographyStyle:
    """Stile dominante del libro originale (servono almeno ``min_count`` occorrenze per decidere).

    ``target`` (codice della lingua d'arrivo) serve solo quando l'originale usa le virgolette
    giapponesi: allora lo stile delle virgolette è quello standard della lingua d'arrivo."""
    curly = guill = straight = ell = dots = curly_ap = straight_ap = dash_spaced = dash_tight = corner = 0
    for text in texts:
        text = _TAG_RE.sub("", text)
        corner += sum(text.count(c) for c in "「」『』")
        curly += text.count("“") + text.count("”")
        guill += text.count("«") + text.count("»")
        straight += text.count('"')
        ell += text.count("…")
        dots += text.count("...")
        curly_ap += len(re.findall(r"(?<=[^\W\d_])’(?=[^\W\d_])", text))
        straight_ap += len(re.findall(r"(?<=[^\W\d_])'(?=[^\W\d_])", text))
        dash_spaced += len(re.findall(r"\s—\s", text))
        dash_tight += len(re.findall(r"\S—\S", text))

    def pick(options: dict[str, int]) -> str | None:
        best = max(options, key=lambda k: options[k])
        return best if options[best] >= min_count else None

    quotes = pick({"curly": curly, "guillemets": guill, "straight": straight, "japanese": corner})
    japanese = quotes == "japanese"
    if japanese:
        code = target.strip().lower().replace("_", "-")
        quotes = TARGET_QUOTES.get(code, TARGET_QUOTES.get(code.split("-")[0], "curly"))
    ellipsis = pick({"…": ell, "...": dots})
    if ellipsis is None and japanese:
        ellipsis = "…"
    apostrophe = pick({"’": curly_ap, "'": straight_ap})
    dash = pick({"spaced": dash_spaced, "tight": dash_tight})
    return TypographyStyle(quotes, ellipsis, apostrophe, None if dash is None else dash == "spaced", japanese)


_JA_QUOTES = {"curly": ("“”", "‘’"), "guillemets": ("«»", "“”"), "straight": ('""', "''")}


def _japanese_quotes(text: str, double_quotes: str, inner: bool) -> str:
    """Virgolette giapponesi rimaste nella traduzione → virgolette dello stile (anche se l'originale
    non le usa): 「」 prima della normalizzazione, 『』 dopo (altrimenti “” diventerebbero «»)."""
    pair = _JA_QUOTES[double_quotes][1 if inner else 0]
    a, b = "『』" if inner else "「」"
    return text.replace(a, pair[0]).replace(b, pair[1]) if a in text or b in text else text


def _straight_to(text: str, open_q: str, close_q: str) -> str:
    out: list[str] = []
    for i, ch in enumerate(text):
        if ch != '"':
            out.append(ch)
            continue
        prev = text[i - 1] if i else ""
        nxt = text[i + 1] if i + 1 < len(text) else ""
        opening = (not prev or prev.isspace() or prev in _OPENERS or prev == ">") and nxt and not nxt.isspace()
        out.append(open_q if opening else close_q)
    return "".join(out)


def _balance(text: str, source: str, open_q: str, close_q: str) -> str:
    """Aggiunge la virgoletta di chiusura/apertura dimenticata quando l'originale ce l'ha."""
    src = _TAG_RE.sub("", source).strip().replace("「", open_q).replace("」", close_q)
    if src.count(open_q) != src.count(close_q):
        return text
    opens, closes = text.count(open_q), text.count(close_q)
    if opens == closes + 1 and src.endswith(close_q):
        tail = _TRAILING_TAGS.search(text)
        cut = tail.start() if tail else len(text)
        body = text[:cut].rstrip()
        if not body.endswith(close_q):
            return body + close_q + text[cut:]
    elif closes == opens + 1 and src.startswith(open_q):
        head = _LEADING_TAGS.match(text)
        cut = head.end() if head else 0
        body = text[cut:].lstrip()
        if not body.startswith(open_q):
            return text[:cut] + open_q + body
    return text


def normalize(text: str, style: TypographyStyle | None, source: str = "") -> str:
    """Applica ``style`` al testo tradotto; ``source`` (originale con tag) serve per bilanciare le virgolette."""
    if not text or style is None or not style.active:
        return text
    if style.double_quotes is not None:
        text = _japanese_quotes(text, style.double_quotes, inner=False)
    if style.double_quotes == "curly":
        text = re.sub(r"«\s*", "“", text)
        text = re.sub(r"\s*»", "”", text)
        text = _straight_to(text, "“", "”")
        text = _balance(text, source, "“", "”")
    elif style.double_quotes == "guillemets":
        text = text.replace("“", "«").replace("”", "»")
        text = _straight_to(text, "«", "»")
        text = _balance(text, source, "«", "»")
    elif style.double_quotes == "straight":
        text = re.sub(r"[“”«»]", '"', text)
    if style.double_quotes is not None:
        text = _japanese_quotes(text, style.double_quotes, inner=True)

    if style.ellipsis == "…":
        text = re.sub(r"\.\s?\.\s?\.", "…", text)
        if style.japanese_quotes:
            text = re.sub(r"…{2,}", "…", text)  # «……» giapponese = un'unica ellissi
    elif style.ellipsis == "...":
        text = text.replace("…", "...")

    if style.apostrophe == "’":
        text = re.sub(r"(?<=[^\W\d_])'(?=[^\W\d_])", "’", text)
        # apostrofo a fine parola («un po'», «mo'»): solo se nel testo non ci sono virgolette
        # singole dritte aperte ('così'), che altrimenti verrebbero scambiate per apostrofi
        if "‘" not in text and not re.search(r"(?:^|[\s(\[“«—>])'(?=[^\W\d_])", text):
            text = re.sub(r"(?<=[^\W\d_])'(?![^\W\d_])", "’", text)
    elif style.apostrophe == "'":
        text = re.sub(r"(?<=[^\W\d_])’(?=[^\W\d_])", "'", text)

    if style.spaced_dash is True:
        text = re.sub(r"(?<=[^\s—])—(?=[^\s—])", " — ", text)
    elif style.spaced_dash is False and not _DIALOGUE_DASH.match(text):
        # «I — I» → «I—I», ma non dopo la punteggiatura («Ciao, — disse») e non nei segmenti che aprono
        # col trattino di dialogo («— Ciao, — disse lui — come va?»: lì i trattini spaziati sono incisi)
        text = re.sub(
            rf"(?<={_AFTER_WORD})[  ]+—[  ]*(?=\S)|(?<={_AFTER_WORD})[  ]*—[  ]+(?=\S)", "—", text
        )
    return text


# carattere prima del trattino che si può attaccare: non spazio, non punteggiatura, non virgoletta
_AFTER_WORD = r"""[^\s,.;:!?…»”"'’)\]—–-]"""
_DIALOGUE_DASH = re.compile(r"^(?:\s*<[tx]\d+/?>)*\s*[—–]")
