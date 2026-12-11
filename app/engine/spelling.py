"""Controllo ortografico leggero della traduzione: segnala parole che non esistono.

I modelli locali a volte inventano forme verbali («Rimanetti», «allanammo») o fondono due parole
(«concozionato», «colprendo»). La validazione dei segmenti non le vede: il testo è tradotto e i tag
sono a posto. Qui ogni parola della traduzione viene cercata in un elenco di parole della lingua
(app/resources/wordlists/<codice>.txt.gz, generato da wordfreq); se la parola non c'è, si prova a
ricondurla a una forma nota togliendo pronomi enclitici e desinenze regolari («allontanammo» →
«allontan-are»), così le coniugazioni rare non diventano falsi allarmi. L'italiano ha regole complete
(verbi irregolari compresi); inglese, francese, spagnolo, portoghese, tedesco e olandese hanno regole più
leggere (desinenze, prefissi, enclitici, parole composte per tedesco e olandese).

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
import unicodedata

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


# --- morfologia leggera per le altre lingue d'arrivo ------------------------------------------------
# Stessa idea dell'italiano, in piccolo: «desinenza → basi possibili» («walked» → «walk», «parlèrent» →
# «parler»). Le regole riducono i falsi allarmi sulle forme rare. Misura (dicembre 2026, elenco ridotto al 60%
# più frequente; parole rare escluse e 3000 refusi finti): accettano il 15-32% delle forme rare e il 3-6% dei
# refusi, come l'italiano (36% / 7%). Tedesco e olandese accettano di più (69% / 25%, 56% / 16%) per via delle
# parole composte; in tedesco però i nomi hanno la maiuscola e a metà frase non vengono controllati.


def _rules(spec: dict[str, str]) -> list[tuple[str, tuple[str, ...]]]:
    """{"base1 base2": "desinenza1 desinenza2 …"} → [(desinenza, basi)], prima le desinenze più lunghe.
    La base "-" è la parola senza desinenza."""
    out: dict[str, tuple[str, ...]] = {}
    for bases, ends in spec.items():
        bs = tuple("" if b == "-" else b for b in bases.split())
        for e in ends.split():
            out[e] = tuple(dict.fromkeys((*out.get(e, ()), *bs)))
    return sorted(out.items(), key=lambda kv: len(kv[0]), reverse=True)


_RULES: dict[str, list[tuple[str, tuple[str, ...]]]] = {
    "en": _rules({
        "-": "s es ed ing er ers est ly ness nesses less ful fully ment ments able ably ism isms ist ists ish",
        "e": "ed ing er ers est es able ably ely",
        "y": "ies ied ier iers iest ily iness inesses iful iless iment",
        "le": "ly",
        "ic": "ically",
    }),
    "fr": _rules({
        "-": "s x e es",
        "er": "e es ent ons ez ais ait aient ions iez ai as a âmes âtes èrent é ée és ées ant "
              "erai eras era erons erez eront erais erait erions eriez eraient asse asses ât assions assiez assent",
        "ir": "is it issons issez issent issais issait issaient issions issiez i ie ies irent îmes îtes "
              "irai iras ira irons irez iront irais irait irions iriez iraient isse isses ît issant",
        "re": "s t ons ez ent ais ait aient ions iez u ue us ues rai ras ra rons rez ront rais rait rions riez raient ant",
        "al": "aux",
        "eau": "eaux",
        "e": "ement",
        "ant": "amment",
        "ent": "emment",
    }),
    "es": _rules({
        "- mente": "s es",
        "o": "a os as ísimo ísima ísimos ísimas",
        "o a": "ito ita itos itas",
        "z": "ces",
        "ar": "o as a amos áis an é aste ó asteis aron aba abas ábamos abais aban ara aras áramos arais aran "
              "ase ases ásemos aseis asen e es emos éis en ando ado ada ados adas aré arás ará aremos aréis arán "
              "aría arías aríamos aríais arían",
        "er": "o es e emos éis en í iste ió imos isteis ieron ía ías íamos íais ían iera ieras iéramos ierais ieran "
              "iese ieses a as amos áis an iendo ido ida idos idas eré erás erá eremos eréis erán ería erías "
              "eríamos eríais erían",
        "ir": "o es e imos ís en í iste ió isteis ieron ía ías íamos íais ían iera ieras iéramos ierais ieran "
              "iese ieses a as amos áis an iendo ido ida idos idas iré irás irá iremos iréis irán iría irías "
              "iríamos iríais irían",
        "a o -": "amente mente",
    }),
    "pt": _rules({
        "-": "s es mente",
        "o": "a os as íssimo íssima",
        "o a": "inho inha inhos inhas",
        "ão": "ões ães ãos",
        "l": "is",
        "m": "ns",
        "ar": "o as a amos ais am ei aste ou astes aram ava avas ávamos áveis avam ara aras áramos áreis "
              "e es emos eis em asse asses ássemos ásseis assem ando ado ada ados adas arei arás ará aremos "
              "areis arão aria arias aríamos aríeis ariam",
        "er": "o es e emos eis em i este eu estes eram ia ias íamos íeis iam era eras êramos êreis "
              "a as amos ais am esse esses êssemos êsseis essem endo ido ida idos idas erei erás erá eremos "
              "ereis erão eria erias eríamos eríeis eriam",
        "ir": "o es e imos is em i iste iu istes iram ia ias íamos íeis iam ira iras a as amos ais am isse "
              "isses íssemos ísseis issem indo ido ida idos idas irei irás irá iremos ireis irão iria irias "
              "iríamos iríeis iriam",
        "a o": "amente",
    }),
    "de": _rules({
        "-": "e en er es em n s st t et te ten tet test tes ste sten ung ungen heit heiten keit keiten lich "
             "liche lichen licher liches ig ige igen iger iges isch ische ischen ischer isches",
        "en": "t te ten tet test end ende enden ender endes",
    }),
    "nl": _rules({
        "-": "e en s es er ere ers st ste te ten de den t d heid heden ing ingen lijk lijke",
        "en": "t te ten de den end ende",
    }),
}
# prefissi che formano parole regolari («unhappy», «rewrite», «ungewöhnlich», «onmogelijk»)
_PREFIXES = {
    "en": "un re non over under out mis pre dis in im counter self semi sub super anti co inter",
    "fr": "re ré dé des in im ir il pré sur sous anti contre",
    "es": "re des in im pre sobre sub anti contra auto",
    "pt": "re des in im pré sobre sub anti contra auto",
    "de": "un ge be ver er zer ent miss vor nach aus ein an ab auf zu über unter durch wieder",
    "nl": "on ge be ver her ont over onder door voor na uit in op af aan mee",
}
# parole composte (tedesco, olandese): testa nota + elemento di congiunzione + coda nota
_COMPOUND_LINKS = {"de": ("", "s", "es", "n", "en", "e", "er"), "nl": ("", "s", "e", "en")}
# pronomi enclitici spagnoli («diciéndole», «dámelo»): via il pronome e l'accento aggiunto
_ES_CLITICS = sorted("melo mela melos melas telo tela telos telas selo sela selos selas noslo nosla "
                     "me te se le les lo la los las nos os".split(), key=len, reverse=True)
# forme regolari sbagliate di verbi irregolari: (desinenze, infiniti; si confronta la fine dell'infinito)
_IRREGULAR: dict[str, list[tuple[tuple[str, ...], tuple[str, ...]]]] = {
    # «teached», «runned», «goed», «thinked»
    "en": [(("ed",), tuple("""teach catch think bring buy fight seek sell tell go run come see take give
        eat drink swim sing ring begin write ride drive rise speak break choose freeze steal wake wear tear
        swear bear know grow throw blow fly draw get forget hold sit stand understand lose find feel keep
        sleep leave meet send spend build lend make say pay lay hear win shoot fall hide bite""".split())),
           (("ing",), ())],
    # «prendu», «mettu», «ouvri», «mouri»
    "fr": [(("u", "ue", "us", "ues"), ("prendre", "mettre", "dire", "écrire", "conduire", "faire", "craindre",
                                       "peindre", "joindre", "naître", "plaindre", "traire")),
           (("i", "ie", "is", "ies"), ("ouvrir", "offrir", "couvrir", "souffrir", "mourir"))],
    # «ponido», «hacido», «escribido», «abrido», «volvido», «rompido»
    "es": [(("ido", "ida", "idos", "idas"), ("poner", "hacer", "escribir", "abrir", "volver", "morir", "romper",
                                             "ver", "cubrir", "resolver", "satisfacer", "decir")),
           (("ado", "ada", "ados", "adas"), ())],
    # «fazido», «dizido», «escrevido», «abrido», «vido»
    "pt": [(("ido", "ida", "idos", "idas"), ("fazer", "dizer", "escrever", "abrir", "ver", "pôr", "cobrir",
                                             "vir", "trazer"))],
}
# varianti della stessa lingua che usano lo stesso elenco di parole
_LIST_ALIAS = {"pt-br": "pt", "no": "nb", "nn": "nb", "zh-hant": "zh"}


def _strip_accents(text: str) -> str:
    return "".join(c for c in unicodedata.normalize("NFD", text) if unicodedata.category(c) != "Mn")


def list_code(code: str) -> str:
    """Codice dell'elenco di parole per una lingua (il portoghese del Brasile usa quello del portoghese)."""
    return _LIST_ALIAS.get(code.casefold(), code.split("-")[0].casefold() if code else code)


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
    return (WORDLIST_DIR / f"{list_code(code)}.txt.gz").exists()


class SpellChecker:
    def __init__(self, code: str, words: frozenset[str]) -> None:
        self.code = code
        self.words = words
        self._cache: dict[str, bool] = {}

    @classmethod
    def for_language(cls, code: str) -> SpellChecker | None:
        """Controllo per la lingua ``code`` oppure None se manca l'elenco di parole."""
        base = list_code(code)
        words = _load(base)
        return cls(base, words) if words else None

    # ------------------------------------------------------------------ parole
    def known(self, word: str) -> bool:
        w = word.casefold()
        hit = self._cache.get(w)
        if hit is None:
            if self.code != "it" and self._wrong_irregular_other(w):
                hit = False  # «teached», «hacido»: forme inventate che compaiono anche nell'elenco (testi del web)
            elif w in self.words:
                hit = True
            elif self.code == "it":
                hit = self._italian_form(w)
            else:
                hit = self._other_form(w)
            self._cache[w] = hit
        return hit

    # ------------------------------------------------- altre lingue (regole leggere)
    def _wrong_irregular_other(self, w: str) -> bool:
        """Forma regolare inventata per un verbo irregolare («teached», «ponido», «prendu»)."""
        for endings, verbs in _IRREGULAR.get(self.code, ()):
            for e in endings:
                if not verbs or not w.endswith(e) or len(w) - len(e) < 2:
                    continue
                stem = w[: -len(e)]
                for v in verbs:
                    if self.code == "en":
                        stems = {stem, stem[:-1]} if len(stem) > 2 and stem[-1] == stem[-2] else {stem}  # «runned»
                        if any(st == v or st.endswith(v) and st[: -len(v)] in ("re", "mis", "over", "under", "out", "fore")
                               for st in stems):
                            return True
                    else:
                        for inf_end in ("er", "ir", "re", "ar", "or", "ôr"):
                            if v.endswith(inf_end) and (stem + inf_end).endswith(v) and (
                                    stem + inf_end == v or stem + inf_end in self.words):
                                return True
        return False

    def _ending_form(self, w: str) -> bool:
        for end, bases in _RULES.get(self.code, ()):
            if w.endswith(end) and len(w) - len(end) >= 3:
                stem = w[: -len(end)]
                if len(end) == 1 and stem.endswith(end):
                    continue  # lettera finale ripetuta («gemachtenn», «caminamoss»): refuso, non desinenza
                if any(stem + b in self.words for b in bases):
                    return True
                # inglese: consonante raddoppiata dopo vocale (stopped, running, bigger; non «walkked»)
                if (self.code == "en" and end in ("ed", "ing", "er", "ers", "est") and len(stem) >= 4
                        and stem[-1] == stem[-2] and stem[-1] in "bdgklmnprtvz" and stem[-3] in "aeiou"
                        and stem[:-1] in self.words):
                    return True
        return False

    def _other_form(self, w: str, depth: int = 0) -> bool:
        if w in self.words:
            return True
        if len(w) < 4 or (depth == 0 and self._wrong_irregular_other(w)):
            return False
        if self._ending_form(w):
            return True
        if depth == 0:
            for p in _PREFIXES.get(self.code, "").split():
                if w.startswith(p) and len(w) - len(p) >= 4 and self._other_form(w[len(p):], 1):
                    return True
            if self.code == "es":
                for c in _ES_CLITICS:
                    if w.endswith(c) and len(w) - len(c) >= 3:
                        base = _strip_accents(w[: -len(c)])
                        if self._other_form(base, 1):
                            return True
        return self._compound(w, depth)

    def _compound(self, w: str, depth: int = 0) -> bool:
        """Parola composta (tedesco, olandese): testa nota + congiunzione + coda nota, al massimo tre parti."""
        links = _COMPOUND_LINKS.get(self.code)
        if links and depth < 2 and len(w) >= (9 if depth == 0 else 7):
            # «Haustür» → «haus» + «tür»; «Arbeitszimmer» → «arbeit» + «s» + «zimmer»;
            # «Haustürschlüssel» → «haus» + («tür» + «schlüssel»)
            for i in range(4 if depth == 0 else 3, len(w) - 3):
                head, tail = w[:i], w[i:]
                if not (tail in self.words or self._ending_form(tail) or self._compound(tail, depth + 1)):
                    continue
                for link in links:
                    if link and not head.endswith(link):
                        continue
                    h = head[: len(head) - len(link)] if link else head
                    if len(h) >= (4 if depth == 0 else 3) and h in self.words:
                        return True
        return False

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
