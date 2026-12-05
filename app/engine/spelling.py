"""Controllo ortografico leggero della traduzione: segnala parole che non esistono.

I modelli locali a volte inventano forme verbali («Rimanetti», «allanammo») o fondono due parole
(«concozionato», «colprendo»). La validazione dei segmenti non le vede: il testo è tradotto e i tag
sono a posto. Qui ogni parola della traduzione viene cercata in un elenco di parole della lingua
(app/resources/wordlists/<codice>.txt.gz, generato da wordfreq); per l'italiano, se la parola non
c'è, si prova a ricondurla a una forma nota togliendo pronomi enclitici e desinenze regolari
(«allontanammo» → «allontan-are»), così le coniugazioni rare non diventano falsi allarmi.

Il controllo segnala e basta: non corregge nulla. Le parole sospette finiscono nel report, nella
revisione affiancata e, se attiva, nella revisione mirata con il modello.

Non viene segnalato:
* ciò che compare anche nell'originale (nomi propri, termini inventati lasciati invariati);
* le parole con l'iniziale maiuscola a metà frase (nomi propri);
* le interiezioni con lettere ripetute («Aaaah», «Hmmm»);
* i termini del glossario e del contesto della storia (vedi ``extra``).
"""

from __future__ import annotations

from collections.abc import Iterable
from functools import lru_cache
import gzip
import logging
from pathlib import Path
import re

log = logging.getLogger(__name__)

WORDLIST_DIR = Path(__file__).resolve().parents[1] / "resources" / "wordlists"

# parola: solo lettere; l'apostrofo la chiude («dell’», «po’» → «dell», «po»)
_WORD_RE = re.compile(r"[^\W\d_]+")
_REPEAT_RE = re.compile(r"(.)\1\1")
_SENTENCE_START = re.compile(r"(?:^|[.!?…:;“”\"«»—–(\[]|<[^>]+>)\s*$")
_TAG_RE = re.compile(r"</?[tx]\d+/?>")
# originale in giapponese/cinese/coreano: i nomi romanizzati non compaiono nell'originale
_CJK_RE = re.compile(r"[\u3040-\u30ff\u3400-\u4dbf\u4e00-\u9fff\uac00-\ud7af]")
# parola fatta di sillabe Hepburn (Kazuto, Asuna, Shiori, Ryūji): probabile nome giapponese
_HEPBURN_RE = re.compile(r"(?:(?:[kgsztdnhbpmr]y?|sh|ch|ts|j|f|w|y)?[aeiouāēīōū]|n)+", re.IGNORECASE)

# --- morfologia italiana (solo per ridurre i falsi allarmi: non serve che sia completa)
# Ogni desinenza si combina solo con le basi compatibili: le desinenze verbali con l'infinito della
# coniugazione giusta («-arono» → «-are», «-evano» → «-ere», «-irono» → «-ire»), quelle nominali
# solo con o/a/e/i. Così «dicetti» non passa più grazie a «dice», né «rimanetti» grazie a «rimanere».
_ARE, _ERE, _IRE = ("are",), ("ere",), ("ire",)
_NOMINAL = ("o", "a", "e", "i")


def _endings(spec: dict[tuple[str, ...], str]) -> dict[str, tuple[str, ...]]:
    out: dict[str, tuple[str, ...]] = {}
    for bases, endings in spec.items():
        for e in endings.split():
            out[e] = tuple(dict.fromkeys((*out.get(e, ()), *bases)))
    return out


_IT_ENDING_BASES = _endings({
    # participi, gerundi, imperfetto, passato remoto, congiuntivo imperfetto
    _ARE: "ato ata ati ate ando ante anti avo avi ava avamo avate avano ai asti ò ammo aste arono "
          "assi asse assimo assero",
    _ERE: "uto uta uti ute evo evi eva evamo evate evano ei etti esti é è emmo este erono ettero "
          "essi esse essimo essero ete",
    _IRE: "ito ita iti ite ivo ivi iva ivamo ivate ivano ii isti ì immo iste irono issi isse issimo issero "
          "iscono isce isco isci iscano isca irò irai irà iremo irete iranno irei iresti irebbe iremmo ireste irebbero",
    _ERE + _IRE: "endo ente enti ono",
    # «-ano»: presente di -are (parlano) e congiuntivo di -ere/-ire (credano, dormano)
    _ARE + _ERE + _IRE: "iamo iate ano",
    # futuro e condizionale: «-erò» vale per -are e -ere (parlerò, crederò), «-irò» per -ire
    _ARE + _ERE: "erò erai erà eremo erete eranno erei eresti erebbe eremmo ereste erebbero",
    # presente: «allontano», «allontani», «allontana»; «-e» solo per -ere/-ire (crede, dorme)
    _NOMINAL + _ARE + _ERE + _IRE: "o i a",
    _NOMINAL + _ERE + _IRE: "e",
    # infinito di una parola nota in un'altra forma («copiare» ← «copio», «annerire» ← «annerisce»)
    _NOMINAL: "are ere ire",
    ("isce",): "ire",
    # avverbi: «certamente» ← «certa», «mollemente» ← «molle», «affabilmente» ← «affabile»
    ("", "e"): "mente",
    # nomi d'agente: «sommatore» ← «sommare», «smaltitore» ← «smaltire»
    ("re",): "tore tori trice trici",
    # nomi in -ato/-uto da nomi («cardinalato», «barbuto»): solo se la radice non è di un verbo
    ("o", "a", "e"): "ato ata ati ate uto uta uti ute",
    # derivazione nominale e aggettivale; «-ino» è anche congiuntivo di -are (parlino)
    _NOMINAL + _ARE: "ino",
    _NOMINAL + ("ore",): "ezza ezze ità ina ini ine etto etta ette ello ella elli elle issimo issima issimi "
                         "issime oso osa osi ose",
    ("ione",): "ioni",
    ("ore",): "ori rice rici",
})
# «-etti» è anche diminutivo plurale («libretti»): vale come nome solo se la radice non è di un verbo
_IT_ENDING_BASES["etti"] = (*_ERE, *_NOMINAL)
# desinenze verbali che valgono come nominali solo se la radice non è di un verbo («bev-ato» no)
_IT_VERB_LIKE = frozenset("etti ato ata ati ate uto uta uti ute".split())
_IT_ENDINGS = sorted(_IT_ENDING_BASES, key=len, reverse=True)
_VERB_BASES = frozenset(("are", "ere", "ire"))
# futuro «-arò» è italiano solo per i verbi brevi (farò, darò, starò e composti)
_IT_SHORT_FUTURE = re.compile(r"(?:f|d|st)ar(?:ò|ai|à|emo|ete|anno|ei|esti|ebbe|emmo|este|ebbero)$")

# Verbi irregolari comuni (e composti: si confronta la fine dell'infinito). Per questi le forme
# «regolari» sono errori: participio («mettuto», «aprito», «scrivuto») o passato remoto forte
# («prendetti», «rimanetti», «venii»). Le due liste sono distinte perché alcuni verbi hanno un solo
# tempo irregolare (tenuto è giusto, tenetti no; aprii è giusto, aprito no).
_IT_IRREGULAR_PP = (
    "prendere", "mettere", "scrivere", "aprire", "coprire", "offrire", "soffrire", "rimanere", "cuocere",
    "leggere", "chiudere", "correre", "decidere", "chiedere", "rispondere", "scegliere", "vincere", "nascere",
    "morire", "togliere", "cogliere", "sciogliere", "ridere", "piangere", "spegnere", "accendere", "rendere",
    "scendere", "spendere", "tendere", "pendere", "fendere", "rompere", "muovere", "uccidere", "dividere",
    "mordere", "giungere", "spingere", "fingere", "pingere", "stringere", "tingere", "cingere", "pungere",
    "porgere", "sorgere", "scorgere", "accorgere", "volgere", "assumere", "presumere", "vivere", "conoscere",
    "crescere", "piacere", "tacere", "giacere", "nuocere", "parere", "redigere", "dirigere", "erigere",
    "esigere", "eleggere", "proteggere", "struggere", "friggere", "affliggere", "figgere", "fondere",
    "nascondere", "radere", "ardere", "espellere", "emergere", "immergere", "aspergere", "esplodere", "rodere",
    "ludere", "invadere", "evadere", "persuadere", "torcere", "spargere", "apparire", "comparire", "ledere",
    "mungere", "ungere",
)
_IT_IRREGULAR_PR = tuple(
    v for v in _IT_IRREGULAR_PP
    if v not in ("aprire", "coprire", "offrire", "soffrire", "morire", "apparire", "comparire")
) + ("vedere", "tenere", "venire", "sapere", "volere", "cadere", "valere")
_IT_PP_BAD = frozenset("uto uta uti ute ito ita".split())
_IT_PR_BAD = frozenset("ei etti é è erono ettero ii ì irono".split())
_IT_IRREGULAR_BAD = _IT_PP_BAD | _IT_PR_BAD
# verbi con infinito contratto: radice → infinito (dicevo ← dire, facevo ← fare, conducevo ← condurre).
# Tutti hanno participio e passato remoto irregolari, tranne «bere» (bevuto, bevetti).
_IT_CONTRACTED = (("dic", "dire"), ("fac", "fare"), ("facc", "fare"), ("pon", "porre"), ("tra", "trarre"), ("duc", "durre"), ("bev", "bere"))
# plurali in -che/-ghi e passati remoti forti in -si/-se/-sero (chiudere → chiusero, convivere → convissero)
_STRONG = ("dere", "ndere", "vere", "gere", "rre", "ttere")
_IT_SPECIAL = (
    ("che", ("ca", "co")), ("chi", ("co", "ca")), ("ghe", ("ga", "go")), ("ghi", ("go", "ga")),
    ("sero", ("dere", "ndere")), ("se", ("dere", "ndere")), ("si", ("dere", "ndere", "rre")),
    ("ssero", _STRONG), ("sse", _STRONG), ("ssi", _STRONG), ("ssuto", ("vere",)), ("ssuta", ("vere",)),
    ("ssuti", ("vere",)), ("ssute", ("vere",)),
)
# futuro e condizionale sincopati (andremo, potrei, vedrò, imporrò, berrei): radice che finisce in consonante
_IT_SYNCOPATED = re.compile(r"(?<=[^aeiouàèéìòù])(?:rò|rai|rà|remo|rete|ranno|rei|resti|rebbe|remmo|reste|rebbero)$")
_IT_CLITICS = sorted(
    """lo la li le ne mi ti si ci vi gli glielo gliela glieli gliele gliene melo mela meli mele mene
    telo tela teli tele tene selo sela seli sele sene celo cela celi cele cene velo vela veli vele vene""".split(),
    key=len,
    reverse=True,
)


@lru_cache(maxsize=8)
def _load(code: str) -> frozenset[str] | None:
    path = WORDLIST_DIR / f"{code}.txt.gz"
    if not path.exists():
        return None
    try:
        with gzip.open(path, "rt", encoding="utf-8") as f:
            return frozenset(line.strip() for line in f if line.strip())
    except OSError as exc:
        log.warning("Elenco di parole illeggibile %s: %s", path, exc)
        return None


def available(code: str) -> bool:
    return (WORDLIST_DIR / f"{code}.txt.gz").exists()


class SpellChecker:
    def __init__(self, code: str, words: frozenset[str]) -> None:
        self.code = code
        self.words = words
        self._cache: dict[str, bool] = {}

    @classmethod
    def for_language(cls, code: str) -> SpellChecker | None:
        """Controllo per la lingua ``code`` oppure None se manca l'elenco di parole."""
        words = _load(code)
        return cls(code, words) if words else None

    # ------------------------------------------------------------------ parole
    def known(self, word: str) -> bool:
        w = word.casefold()
        hit = self._cache.get(w)
        if hit is None:
            hit = w in self.words or (self.code == "it" and self._italian_form(w))
            self._cache[w] = hit
        return hit

    def _italian_form(self, w: str) -> bool:
        if self._wrong_irregular(w):
            return False
        candidates = {w}
        for c in _IT_CLITICS:  # «rinchiuderla» → «rinchiuder» → «rinchiudere»
            if w.endswith(c) and len(w) - len(c) >= 3:
                base = w[: -len(c)]
                if base.endswith("r"):  # infinito troncato: rinchiuder-la, condur-la
                    candidates |= {base + "e", base + "re"}
                elif base[-1] in "aeiouàèéìòù":  # imperativo, gerundio, participio: alzando-si, fermate-vi
                    candidates.add(base)
        for c in candidates:
            if c in self.words:
                return True
            for end, bases in _IT_SPECIAL:  # «vampiriche» → «vampirico», «socchiusero» → «socchiudere»
                if c.endswith(end) and len(c) - len(end) >= 3 and any(c[: -len(end)] + b in self.words for b in bases):
                    return True
            for e in _IT_ENDINGS:  # «allontanammo» → «allontan» + «are»
                if c.endswith(e) and len(c) - len(e) >= 2 and self._stem_ok(c[: -len(e)], e):
                    return True
            if _IT_SHORT_FUTURE.search(c) and c[: c.rfind("ar")] + "are" in self.words:
                return True
            m = _IT_SYNCOPATED.search(c)
            if m and len(c) - len(m.group(0)) >= 2:
                stem = c[: m.start()]
                if any(stem + b in self.words for b in ("are", "ere", "ire", "re", "e")):
                    return True
            if c.endswith("vano") and c[:-2] in self.words:
                return True  # imperfetto: aveva → avevano, dava → davano
        return False

    def _verbs(self, stem: str) -> dict[str, str]:
        """Infiniti noti con questa radice: {"are"|"ere"|"ire": infinito} (i contratti valgono come -ere)."""
        found = {b: stem + b for b in ("are", "ere", "ire") if stem + b in self.words}
        if "are" not in found:
            # «abbracc-erò» ← «abbracciare», «avv-iamo» ← «avviare», «blocch-erò» ← «bloccare»
            for inf in (stem + "iare", stem[:-1] + "are" if stem.endswith(("ch", "gh")) else ""):
                if inf and inf in self.words:
                    found["are"] = inf
                    break
        for root, inf in _IT_CONTRACTED:
            # prima del latino «dicere»/«facere» (presente nell'elenco di parole) vale l'italiano «dire»/«fare»
            if stem.endswith(root) and stem[: -len(root)] + inf in self.words:
                found["ere"] = stem[: -len(root)] + inf
        return found

    @staticmethod
    def _irregular(verb: str, base: str, ending: str) -> bool:
        """Forma regolare sbagliata per un verbo irregolare («prend-etti», «apr-ito», «dic-etti»)."""
        # i contratti stanno sotto "ere" (dic-evo ← dire); «impallidire» è un vero -ire
        contracted = base == "ere" and verb.endswith(("dire", "fare", "porre", "trarre", "durre"))
        if ending in _IT_PP_BAD:
            return contracted or verb.endswith(_IT_IRREGULAR_PP)
        if ending in _IT_PR_BAD:
            return contracted or verb.endswith(_IT_IRREGULAR_PR)
        return False

    def _wrong_irregular(self, w: str) -> bool:
        for e in _IT_IRREGULAR_BAD:
            if w.endswith(e) and len(w) - len(e) >= 3:
                verbs = self._verbs(w[: -len(e)])
                if any(b in _IT_ENDING_BASES[e] and self._irregular(v, b, e) for b, v in verbs.items()):
                    return True
        return False

    def _stem_ok(self, stem: str, ending: str) -> bool:
        """La radice con la desinenza ``ending`` porta a una parola nota della coniugazione giusta."""
        bases = _IT_ENDING_BASES[ending]
        verbs = self._verbs(stem)
        if any(b in bases for b in verbs):
            return True
        if ending[:2] == "ut" and verbs.get("ire", "").endswith("venire"):
            return True  # venuto, avvenuto, convenuto
        if ending[:2] == "it" and verbs.get("ere", "").endswith("sistere"):
            return True  # esistito, insistito, consistito
        if ending in ("ano", "ono") and stem.endswith(("ng", "lg")) and any(stem + v in self.words for v in "oa"):
            return True  # contengono, rimangano, salgono (tengo, rimanga)
        if ending in _IT_VERB_LIKE and verbs:
            return False  # radice di un verbo: «-etti», «-ato» non sono nominali («dic-etti», «bev-ato»)
        if len(stem) < 3:
            return False  # radici di due lettere solo con un verbo noto («us-arono» ← «usare»)
        for b in bases:
            if b in _VERB_BASES or stem + b not in self.words:
                continue
            # «cuocete», «aprite» sono seconde plurali, non nomi: non reggono «cuoceto», «aprito»
            if b == "e" and stem.endswith("t") and stem[:-1] + "re" in self.words:
                continue
            return True
        return False

    def suspicious(self, translation: str, source: str = "", extra: Iterable[str] = ()) -> list[str]:
        """Parole della traduzione che non risultano esistere (senza ripetizioni, in ordine)."""
        text = _TAG_RE.sub("", translation)
        allowed = {w.casefold() for w in _WORD_RE.findall(_TAG_RE.sub("", source))}
        for item in extra:
            allowed |= {w.casefold() for w in _WORD_RE.findall(item)}
        out: list[str] = []
        seen: set[str] = set()
        cjk_source = bool(_CJK_RE.search(source))
        for m in _WORD_RE.finditer(text):
            word = m.group(0)
            low = word.casefold()
            if len(low) < 4 or low in seen or low in allowed or _REPEAT_RE.search(low):
                continue
            # iniziale maiuscola a metà frase: quasi sempre un nome proprio
            if word[0].isupper() and not _SENTENCE_START.search(text[: m.start()]):
                continue
            # originale giapponese: nome romanizzato a inizio frase («Kazuto entrò.»)
            if word[0].isupper() and cjk_source and _HEPBURN_RE.fullmatch(low) and not self.known(low):
                continue
            if not self.known(low):
                seen.add(low)
                out.append(word)
        return out


def frequent_words(texts: Iterable[str], min_count: int = 3) -> set[str]:
    """Parole che ricorrono almeno ``min_count`` volte: termini voluti (es. «magicologia»), non refusi."""
    counts: dict[str, int] = {}
    for text in texts:
        for w in _WORD_RE.findall(_TAG_RE.sub("", text)):
            low = w.casefold()
            counts[low] = counts.get(low, 0) + 1
    return {w for w, n in counts.items() if n >= min_count}
