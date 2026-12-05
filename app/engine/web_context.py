"""Informazioni sulla serie raccolte online (AniList, Wikipedia, wiki Fandom).

Vengono inviati solo il titolo della serie e i nomi delle pagine della wiki: il testo del libro
non lascia mai il computer. I dati trovati servono a due cose:

* come *riferimento* per l'analisi con l'LLM (che li incrocia con l'estratto del libro);
* per completare in modo deterministico i personaggi (genere, alias) già presenti nel libro.

Tutto ciò che arriva dal web è un suggerimento: i dati inseriti dall'utente hanno sempre la precedenza.
"""

from __future__ import annotations

from dataclasses import asdict, dataclass, field
import hashlib
import json
import logging
from pathlib import Path
import re
import time
from typing import Any, Callable
from urllib.parse import urlparse

import requests

from app import __version__
from app.engine.glossary import HONORIFIC_RE
from app.engine.story_context import GENDER_MAP, Character, StoryContext

log = logging.getLogger(__name__)

USER_AGENT = f"ShioriShift/{__version__} (+https://github.com/LainX84/ShioriShift)"
ANILIST_URL = "https://graphql.anilist.co"
CACHE_TTL = 14 * 24 * 3600  # le informazioni di una serie cambiano poco

Status = Callable[[str], None] | None

_GENDER_MAP = GENDER_MAP  # stessa mappa del contesto della storia
# categorie Fandom comuni per i termini del mondo narrativo
_TERM_CATEGORIES = ("Terminology", "Glossary", "Magic", "Spells", "Skills", "Abilities", "Locations", "Places",
                    "Countries", "Organizations", "Races", "Species", "Items", "Titles")
_CHAR_CATEGORIES = ("Characters", "Character")
_TITLE_NOISE = re.compile(
    r"\s*[\(\[](?:light\s*novel|novel|ln|manga|e-?book|ebook|premium|j-novel club)[^\)\]]*[\)\]]"
    r"|[\s,:\-–—]*\b(?:vol(?:ume)?\.?|v|book|part|tomo|libro)\s*\d+(?:\.\d+)?\b.*$",
    re.IGNORECASE,
)


# --------------------------------------------------------------------- modello
@dataclass(slots=True)
class WebCharacter:
    name: str
    native: str = ""
    aliases: list[str] = field(default_factory=list)
    gender: str = "unknown"  # male | female | unknown
    description: str = ""
    source: str = ""


@dataclass(slots=True)
class WebTerm:
    name: str
    description: str = ""
    source: str = ""


@dataclass(slots=True)
class WebReference:
    query: str = ""
    series_title: str = ""
    native_title: str = ""
    local_title: str = ""  # titolo nella lingua di destinazione (es. edizione italiana dell'anime/manga)
    summary: str = ""
    characters: list[WebCharacter] = field(default_factory=list)
    terms: list[WebTerm] = field(default_factory=list)
    sources: list[str] = field(default_factory=list)

    @property
    def is_empty(self) -> bool:
        return not (self.series_title or self.summary or self.characters or self.terms)

    def to_dict(self) -> dict[str, Any]:
        return asdict(self)

    @classmethod
    def from_dict(cls, data: dict[str, Any]) -> WebReference:
        return cls(
            query=str(data.get("query", "")),
            series_title=str(data.get("series_title", "")),
            native_title=str(data.get("native_title", "")),
            local_title=str(data.get("local_title", "")),
            summary=str(data.get("summary", "")),
            characters=[WebCharacter(**{k: v for k, v in c.items() if k in WebCharacter.__slots__})
                        for c in data.get("characters", []) if isinstance(c, dict) and c.get("name")],
            terms=[WebTerm(**{k: v for k, v in x.items() if k in WebTerm.__slots__})
                   for x in data.get("terms", []) if isinstance(x, dict) and x.get("name")],
            sources=[str(s) for s in data.get("sources", [])],
        )

    def filtered(self, book_text: str) -> WebReference:
        """Solo personaggi e termini che compaiono davvero nel libro (niente volumi futuri nel prompt)."""
        index = _NameIndex(book_text)
        return WebReference(
            query=self.query, series_title=self.series_title, native_title=self.native_title,
            local_title=self.local_title, summary=self.summary,
            characters=[c for c in self.characters if index.has_character(c)],
            terms=[x for x in self.terms if index.has_phrase(x.name)],
            sources=list(self.sources),
        )

    def render(self, target_language: str, max_chars: int = 4000) -> str:
        """Testo compatto da passare all'LLM come riferimento."""
        head: list[str] = []
        if self.series_title:
            native = f" ({self.native_title})" if self.native_title else ""
            head.append(f"Series: {self.series_title}{native}")
        if self.local_title:
            head.append(f"Official {target_language} title of the series/adaptation: {self.local_title}")
        if self.summary:
            head.append(f"Premise: {_clip(self.summary, 500)}")
        out = "\n".join(head)
        if self.characters:
            out += "\nCharacters (from online databases):"
            for c in self.characters:
                extra = []
                if c.aliases:
                    extra.append("aka " + ", ".join(c.aliases[:4]))
                if c.gender != "unknown":
                    extra.append(c.gender)
                desc = f" – {_clip(c.description, 140)}" if c.description else ""
                line = f"\n- {c.name}" + (f" [{'; '.join(extra)}]" if extra else "") + desc
                if len(out) + len(line) > max_chars * 0.8:
                    break
                out += line
        if self.terms:
            out += "\nWorld-specific terms (from the fan wiki):"
            for x in self.terms:
                desc = f" – {_clip(x.description, 120)}" if x.description else ""
                line = f"\n- {x.name}{desc}"
                if len(out) + len(line) > max_chars:
                    break
                out += line
        return out[:max_chars]


# ------------------------------------------------------------------- utilità
def _clip(text: str, n: int) -> str:
    text = re.sub(r"\s+", " ", text).strip()
    if len(text) <= n:
        return text
    cut = text[:n]
    dot = cut.rfind(". ")
    return (cut[: dot + 1] if dot > n * 0.5 else cut.rstrip() + "…")


def norm_gender(value: str) -> str:
    v = re.sub(r"<[^>]+>|\[\[|\]\]", "", str(value or "")).strip().lower()
    v = re.split(r"[\s,;/(]", v, maxsplit=1)[0] if v else ""
    return _GENDER_MAP.get(v, "unknown")


def clean_title(title: str) -> str:
    """«The Apothecary Diaries: Volume 3 (Light Novel)» → «The Apothecary Diaries»."""
    t = _TITLE_NOISE.sub("", title or "").strip(" -–—:,")
    t = _TITLE_NOISE.sub("", t).strip(" -–—:,")  # anche «(Light Novel) Vol. 2»
    return re.sub(r"\s+", " ", t) or (title or "").strip()


def search_variants(title: str) -> list[str]:
    """Varianti di ricerca: titolo pulito e, se c'è un sottotitolo, solo la parte principale."""
    base = clean_title(title)
    out = [base]
    for sep in (":", " – ", " — ", " - "):
        if sep in base:
            main = base.split(sep, 1)[0].strip()
            if len(main) >= 4 and main not in out:
                out.append(main)
            break
    return out


def strip_spoilers(text: str) -> str:
    """Toglie gli spoiler marcati di AniList (~!…!~), markdown e HTML."""
    text = re.sub(r"~!.*?!~", "", text or "", flags=re.DOTALL)
    text = re.sub(r"<br\s*/?>", "\n", text)
    text = re.sub(r"<[^>]+>", "", text)
    text = re.sub(r"__([^_]+)__|\*\*([^*]+)\*\*", lambda m: m.group(1) or m.group(2), text)
    text = re.sub(r"\[([^\]]+)\]\([^)]+\)", r"\1", text)
    # righe «Height: 160 cm» ecc. in testa alle schede di AniList
    lines = [ln for ln in text.splitlines() if not re.match(r"^\s*[A-Z][\w ]{1,20}:\s", ln)]
    return re.sub(r"\s+", " ", " ".join(lines)).strip()


def strip_wikitext(text: str) -> str:
    """Conversione grossolana wikitext → testo del primo paragrafo (dopo l'infobox)."""
    t = text or ""
    for _ in range(4):  # template annidati
        t = re.sub(r"\{\{[^{}]*\}\}", "", t)
    t = re.sub(r"\{\|.*?\|\}", "", t, flags=re.DOTALL)  # tabelle
    t = re.sub(r"<ref[^>]*/>|<ref[^>]*>.*?</ref>", "", t, flags=re.DOTALL)
    t = re.sub(r"<!--.*?-->", "", t, flags=re.DOTALL)
    t = re.sub(r"\[\[(?:File|Image|Category|Immagine|Categoria):[^\]]*\]\]", "", t, flags=re.IGNORECASE)
    t = re.sub(r"\[\[(?:[^\]|]*\|)?([^\]]*)\]\]", r"\1", t)
    t = re.sub(r"\[https?://\S+\s*([^\]]*)\]", r"\1", t)
    t = re.sub(r"'{2,}", "", t)
    t = re.sub(r"<[^>]+>", "", t)
    paragraphs = []
    for block in re.split(r"\n\s*\n", t):
        block = block.strip()
        if not block or block.startswith(("=", "*", "#", "|", "!", "__")):
            continue
        paragraphs.append(re.sub(r"\s+", " ", block))
        if len(" ".join(paragraphs)) > 300:
            break
    return " ".join(paragraphs).strip()


def infobox_field(wikitext: str, *names: str) -> str:
    for name in names:
        # [ \t]* e non \s*: con un campo vuoto («| alias =») \s* scavalcava l'a capo e prendeva
        # la riga successiva («| race = Vampire» finiva tra gli alias di Lilana)
        m = re.search(rf"^[ \t]*\|[ \t]*{re.escape(name)}[ \t]*=[ \t]*(.+?)[ \t]*$", wikitext or "", re.IGNORECASE | re.MULTILINE)
        if m and m.group(1).strip():
            return m.group(1).strip()
    return ""


def _split_aliases(value: str) -> list[str]:
    value = re.sub(r"\{\{[^{}]*\}\}|<ref.*?</ref>|<[^>]+>", ",", value or "")
    value = re.sub(r"\[\[(?:[^\]|]*\|)?([^\]]*)\]\]", r"\1", value).replace("'''", "").replace("''", "")
    parts = re.split(r"\s*(?:,|;|\n|\*|<br>|\bor\b)\s*", value)
    return [p.strip(" \"“”'") for p in parts if 1 < len(p.strip()) <= 40]


# fine del nome: fine parola, genitivo («Ren's») oppure onorifico col trattino («Miyako-san»)
_NAME_END = rf"(?:['’]s)?(?:(?![\w-])|(?=-{HONORIFIC_RE}(?!\w)))"


class _NameIndex:
    """Ricerca veloce di nomi e frasi nel testo del libro (parola intera, senza maiuscole/minuscole)."""

    def __init__(self, text: str) -> None:
        self.text = text or ""
        self.words: set[str] = set()
        for w in re.findall(r"[^\W\d_][\w'’-]*", self.text):
            w = w.casefold()
            self.words.add(w)
            # «miyako-san» → «miyako», «san»; «ren's» → «ren»
            base = re.sub(r"['’]s$", "", w)
            self.words.add(base)
            self.words.update(p for p in re.split(r"[-'’]", base) if p)

    def has_phrase(self, phrase: str) -> bool:
        phrase = phrase.strip()
        if not phrase:
            return False
        words = phrase.split()
        if not all(w.casefold().strip(".,'’") in self.words for w in words if len(w) > 2):
            return False
        pattern = r"\s+".join(re.escape(w) for w in words)
        return re.search(rf"(?<![\w-]){pattern}{_NAME_END}", self.text, re.IGNORECASE) is not None

    def has_character(self, c: WebCharacter) -> bool:
        if any(self.has_phrase(n) for n in (c.name, *c.aliases)):
            return True
        # nome proprio da solo (es. «Maomao», «Anis»), purché non sia una parola comune minuscola nel testo
        for part in c.name.split():
            if len(part) >= 4 and part.casefold() in self.words and self._capitalized_mid_sentence(part):
                return True
        return False

    def _capitalized_mid_sentence(self, word: str) -> bool:
        """Il nome compare con la maiuscola anche a metà frase (esclude «Will», «Rose» a inizio frase)."""
        for m in re.finditer(rf"(?<![\w-]){re.escape(word)}{_NAME_END}", self.text):
            before = self.text[: m.start()].rstrip(" \t\"“‘'(")
            if before and (before[-1].isalnum() or before[-1] in ",;:"):
                return True
        return False


# -------------------------------------------------------------------- client
class WebLookup:
    def __init__(self, session: requests.Session | None = None, cache_dir: Path | None = None,
                 timeout: float = 15.0) -> None:
        self.session = session or requests.Session()
        self.session.headers.setdefault("User-Agent", USER_AGENT)
        self.cache_dir = cache_dir
        self.timeout = timeout

    # ------------------------------------------------------------- http/cache
    def _cache_path(self, key: str) -> Path | None:
        if self.cache_dir is None:
            return None
        return self.cache_dir / (hashlib.sha1(key.encode("utf-8")).hexdigest() + ".json")

    def _request(self, method: str, url: str, params: dict | None = None, body: dict | None = None) -> Any:
        key = json.dumps([method, url, params, body], sort_keys=True, ensure_ascii=False)
        path = self._cache_path(key)
        if path and path.exists() and time.time() - path.stat().st_mtime < CACHE_TTL:
            try:
                return json.loads(path.read_text(encoding="utf-8"))
            except (OSError, json.JSONDecodeError):
                pass
        for attempt in range(3):
            if method == "POST":
                resp = self.session.post(url, json=body, timeout=self.timeout, headers={"Accept": "application/json"})
            else:
                resp = self.session.get(url, params=params, timeout=self.timeout)
            if resp.status_code == 429 and attempt < 2:  # limite di richieste: aspetta e riprova
                time.sleep(min(float(resp.headers.get("Retry-After", 2) or 2), 10))
                continue
            break
        if resp.status_code == 404:
            return None
        resp.raise_for_status()
        try:
            data = resp.json()
        except ValueError:
            return None
        if path:
            try:
                path.parent.mkdir(parents=True, exist_ok=True)
                path.write_text(json.dumps(data, ensure_ascii=False), encoding="utf-8")
            except OSError:
                pass
        return data

    # ---------------------------------------------------------------- AniList
    _ANILIST_QUERY = """
query ($search: String, $format: MediaFormat) {
  Media(search: $search, type: MANGA, format: $format) {
    siteUrl
    title { romaji english native }
    synonyms
    description(asHtml: false)
    characters(sort: [ROLE, RELEVANCE], perPage: 25) {
      edges { role node { name { full native alternative } gender description(asHtml: false) } }
    }
  }
}"""

    def anilist(self, title: str) -> WebReference | None:
        for search in search_variants(title):
            for fmt in ("NOVEL", None):
                body = {"query": self._ANILIST_QUERY, "variables": {"search": search, "format": fmt}}
                try:
                    data = self._request("POST", ANILIST_URL, body=body)
                except requests.HTTPError as exc:
                    if exc.response is not None and exc.response.status_code == 404:
                        continue  # AniList risponde 404 quando non trova nulla
                    raise
                media = ((data or {}).get("data") or {}).get("Media")
                if media:
                    return self._parse_anilist(media, search)
        return None

    @staticmethod
    def _parse_anilist(media: dict[str, Any], query: str) -> WebReference:
        titles = media.get("title") or {}
        chars: list[WebCharacter] = []
        for edge in ((media.get("characters") or {}).get("edges") or []):
            node = edge.get("node") or {}
            name = node.get("name") or {}
            full = str(name.get("full") or "").strip()
            if not full:
                continue
            aliases = [a.strip() for a in name.get("alternative") or [] if a and a.strip() and a.strip() != full]
            chars.append(WebCharacter(
                name=full,
                native=str(name.get("native") or ""),
                aliases=aliases[:6],
                gender=norm_gender(node.get("gender") or ""),
                description=_clip(strip_spoilers(node.get("description") or ""), 220),
                source="AniList",
            ))
        return WebReference(
            query=query,
            series_title=str(titles.get("english") or titles.get("romaji") or ""),
            native_title=str(titles.get("native") or ""),
            summary=_clip(strip_spoilers(media.get("description") or ""), 600),
            characters=chars,
            sources=[str(media.get("siteUrl") or "https://anilist.co")],
        )

    # -------------------------------------------------------------- Wikipedia
    def wikipedia(self, title: str, target_lang: str) -> tuple[str, str, str]:
        """(riassunto inglese, titolo nella lingua di destinazione, url) per la serie."""
        api = "https://en.wikipedia.org/w/api.php"
        page = ""
        for search in search_variants(title):
            data = self._request("GET", api, params={
                "action": "query", "list": "search", "srsearch": f"{search} light novel", "srlimit": 3,
                "format": "json", "formatversion": 2,
            })
            hits = ((data or {}).get("query") or {}).get("search") or []
            words = {w.casefold() for w in re.findall(r"\w{3,}", search)}
            for hit in hits:
                hw = {w.casefold() for w in re.findall(r"\w{3,}", hit.get("title", ""))}
                if words and len(words & hw) >= max(1, len(words) // 2):
                    page = hit["title"]
                    break
            if page:
                break
        if not page:
            return "", "", ""
        data = self._request("GET", api, params={
            "action": "query", "prop": "extracts|langlinks", "exintro": 1, "explaintext": 1, "redirects": 1,
            "lllang": target_lang, "titles": page, "format": "json", "formatversion": 2,
        })
        pages = ((data or {}).get("query") or {}).get("pages") or []
        if not pages:
            return "", "", ""
        p = pages[0]
        local = ""
        for ll in p.get("langlinks") or []:
            local = str(ll.get("title") or "")
        url = "https://en.wikipedia.org/wiki/" + str(p.get("title", page)).replace(" ", "_")
        return _clip(str(p.get("extract") or ""), 600), local, url

    # ----------------------------------------------------------------- Fandom
    @staticmethod
    def fandom_api(wiki_url: str) -> str:
        """Dall'indirizzo di una wiki (anche di una pagina) all'endpoint api.php."""
        u = wiki_url.strip()
        if not u:
            return ""
        if "://" not in u:
            u = "https://" + (u if "." in u else f"{u}.fandom.com")
        p = urlparse(u)
        lang = ""
        m = re.match(r"^/([a-z]{2,3}(?:-[a-z]+)?)/(?:wiki/|$)", p.path)
        if m and p.netloc.endswith("fandom.com"):
            lang = "/" + m.group(1)
        return f"{p.scheme}://{p.netloc}{lang}/api.php"

    def guess_fandom(self, title: str) -> str:
        """Prova qualche sottodominio *.fandom.com plausibile e verifica che la wiki esista."""
        candidates: list[str] = []
        for variant in search_variants(title):
            words = re.findall(r"[a-z0-9]+", variant.lower())
            words_no_the = [w for w in words if w not in ("the", "a", "an")]
            for c in ("-".join(words), "".join(words), "".join(words_no_the), words_no_the[0] if words_no_the else ""):
                if len(c) >= 4 and c not in candidates:
                    candidates.append(c)
        title_words = {w.casefold() for w in re.findall(r"\w{3,}", clean_title(title))}
        for sub in candidates[:4]:
            api = f"https://{sub}.fandom.com/api.php"
            try:
                data = self._request("GET", api, params={"action": "query", "meta": "siteinfo", "format": "json"})
            except (requests.RequestException, ValueError):
                continue
            name = str((((data or {}).get("query") or {}).get("general") or {}).get("sitename", ""))
            if name and title_words & {w.casefold() for w in re.findall(r"\w{3,}", name)}:
                return api
        return ""

    def _category(self, api: str, category: str, limit: int = 300) -> list[str]:
        data = self._request("GET", api, params={
            "action": "query", "list": "categorymembers", "cmtitle": f"Category:{category}",
            "cmnamespace": 0, "cmlimit": min(limit, 500), "format": "json",
        })
        members = ((data or {}).get("query") or {}).get("categorymembers") or []
        return [str(m.get("title", "")) for m in members if m.get("title")]

    def _wikitexts(self, api: str, titles: list[str]) -> dict[str, str]:
        out: dict[str, str] = {}
        for i in range(0, len(titles), 25):
            data = self._request("GET", api, params={
                "action": "query", "prop": "revisions", "rvprop": "content", "rvslots": "main",
                "titles": "|".join(titles[i : i + 25]), "redirects": 1, "format": "json", "formatversion": 2,
            })
            for p in ((data or {}).get("query") or {}).get("pages") or []:
                revs = p.get("revisions") or []
                if revs:
                    slot = (revs[0].get("slots") or {}).get("main") or {}
                    out[str(p.get("title", ""))] = str(slot.get("content") or revs[0].get("content") or "")
        return out

    def fandom(self, api: str, book_text: str, max_pages: int = 40) -> tuple[list[WebCharacter], list[WebTerm]]:
        index = _NameIndex(book_text)
        names: list[str] = []
        for cat in _CHAR_CATEGORIES:
            names = self._category(api, cat)
            if names:
                break
        present = [n for n in names if index.has_character(WebCharacter(re.sub(r"\s*\(.*?\)$", "", n)))][:max_pages]
        chars: list[WebCharacter] = []
        for page, text in self._wikitexts(api, present).items():
            clean = re.sub(r"\s*\(.*?\)$", "", page)  # «Rose (Character)» → «Rose»
            gender = norm_gender(infobox_field(text, "gender", "sex", "genere"))
            if gender == "unknown":  # dai pronomi del primo paragrafo
                intro = strip_wikitext(text)
                he = len(re.findall(r"\b(he|his|him)\b", intro, re.IGNORECASE))
                she = len(re.findall(r"\b(she|her|hers)\b", intro, re.IGNORECASE))
                if max(he, she) >= 2 and min(he, she) == 0:
                    gender = "male" if he else "female"
            aliases = _split_aliases(infobox_field(text, "alias", "aliases", "nickname", "nicknames", "epithet"))
            chars.append(WebCharacter(name=clean, aliases=[a for a in aliases if a != clean][:6], gender=gender,
                                      description=_clip(strip_wikitext(text), 220), source="Fandom"))
        terms: list[WebTerm] = []
        seen: set[str] = {c.name.casefold() for c in chars}
        term_pages: list[str] = []
        for cat in _TERM_CATEGORIES:
            for n in self._category(api, cat, limit=200):
                clean = re.sub(r"\s*\(.*?\)$", "", n)
                if clean.casefold() not in seen and index.has_phrase(clean):
                    seen.add(clean.casefold())
                    term_pages.append(n)
            if len(term_pages) >= max_pages:
                break
        texts = self._wikitexts(api, term_pages[:max_pages])
        for page in term_pages[:max_pages]:
            terms.append(WebTerm(name=re.sub(r"\s*\(.*?\)$", "", page),
                                 description=_clip(strip_wikitext(texts.get(page, "")), 160), source="Fandom"))
        return chars, terms

    # ------------------------------------------------------------------ tutto
    def gather(self, title: str, target_lang: str, book_text: str, wiki_url: str = "",
               status: Status = None) -> WebReference:
        """Interroga tutte le fonti; un errore su una fonte non blocca le altre."""
        ref = WebReference(query=clean_title(title))

        def say(msg: str) -> None:
            if status:
                status(msg)

        say("AniList…")
        try:
            found = self.anilist(title)
            if found:
                ref = found
        except (requests.RequestException, ValueError) as exc:
            log.warning("AniList non raggiungibile: %s", exc)

        say("Wikipedia…")
        try:
            summary, local, url = self.wikipedia(ref.series_title or title, target_lang)
            if summary and not ref.summary:
                ref.summary = summary
            ref.local_title = local
            if url:
                ref.sources.append(url)
        except (requests.RequestException, ValueError) as exc:
            log.warning("Wikipedia non raggiungibile: %s", exc)

        say("Fandom…")
        try:
            api = self.fandom_api(wiki_url) if wiki_url else self.guess_fandom(ref.series_title or title)
            if api:
                chars, terms = self.fandom(api, book_text)
                _merge_characters(ref.characters, chars)
                ref.terms.extend(terms)
                if chars or terms:
                    ref.sources.append(api.removesuffix("api.php"))
        except (requests.RequestException, ValueError) as exc:
            log.warning("Wiki Fandom non raggiungibile: %s", exc)
        return ref


def _merge_characters(base: list[WebCharacter], extra: list[WebCharacter]) -> None:
    """Aggiunge a ``base`` i personaggi di ``extra``, completando genere/alias di quelli già presenti."""
    def keys(c: WebCharacter) -> set[str]:
        return {c.name.casefold(), *(a.casefold() for a in c.aliases)}

    for e in extra:
        match = next((b for b in base if keys(b) & keys(e) or _same_person(b.name, e.name)), None)
        if match is None:
            base.append(e)
            continue
        if match.gender == "unknown":
            match.gender = e.gender
        for a in e.aliases:
            if a.casefold() not in keys(match):
                match.aliases.append(a)
        if not match.description:
            match.description = e.description


def _same_person(a: str, b: str) -> bool:
    """«Anisphia Wynn Palettia» e «Anisphia» (stesso nome proprio, almeno 4 lettere)."""
    pa, pb = a.split(), b.split()
    if not pa or not pb:
        return False
    if len(pa) == 1 or len(pb) == 1:
        short, long_ = (pa, pb) if len(pa) == 1 else (pb, pa)
        return len(short[0]) >= 4 and short[0].casefold() in {w.casefold() for w in long_}
    return {w.casefold() for w in pa} == {w.casefold() for w in pb}  # ordine nome/cognome invertito


# --------------------------------------------------------------- applicazione
def apply_reference(ctx: StoryContext, ref: WebReference) -> tuple[StoryContext, int, int]:
    """Completa ``ctx`` con i personaggi di ``ref`` (già filtrati sul libro).

    Non sovrascrive mai i dati esistenti: aggiunge personaggi mancanti, riempie i generi «unknown»
    e aggiunge alias. Ritorna (contesto, personaggi aggiunti, personaggi completati).
    """
    added = completed = 0
    chars = list(ctx.characters)

    def find(wc: WebCharacter) -> Character | None:
        names = {wc.name.casefold(), *(a.casefold() for a in wc.aliases)}
        for c in chars:
            if names & {c.name.casefold(), *(a.casefold() for a in c.aliases)} or _same_person(c.name, wc.name):
                return c
        return None

    for wc in ref.characters:
        c = find(wc)
        if c is None:
            chars.append(Character(name=wc.name, gender=wc.gender, aliases=list(wc.aliases[:4]),
                                   note="", source=wc.source))
            added += 1
            continue
        changed = False
        if c.gender == "unknown" and wc.gender != "unknown":
            c.gender = wc.gender
            changed = True
        existing = {c.name.casefold(), *(a.casefold() for a in c.aliases)}
        for a in [wc.name, *wc.aliases]:
            if a.casefold() not in existing and len(c.aliases) < 6:
                c.aliases.append(a)
                existing.add(a.casefold())
                changed = True
        if changed:
            if wc.source and wc.source not in (c.source or ""):
                c.source = ", ".join(x for x in (c.source, wc.source) if x)
            completed += 1
    ctx.characters = chars
    for url in ref.sources:
        if url not in ctx.web_sources:
            ctx.web_sources.append(url)
    return ctx, added, completed
