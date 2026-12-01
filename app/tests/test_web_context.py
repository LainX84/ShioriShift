"""Ricerca online del contesto: tutte le risposte HTTP sono finte, nessuna rete."""

from __future__ import annotations

import json

from app.engine.story_context import Character, StoryContext, analyze_story
from app.engine.web_context import (
    WebCharacter,
    WebLookup,
    WebReference,
    WebTerm,
    apply_reference,
    clean_title,
    infobox_field,
    norm_gender,
    strip_spoilers,
    strip_wikitext,
)
from app.llm.base import LLMClient

BOOK = (
    "Anis ran through the palace garden. Princess Anisphia had never cared for etiquette, and Euphyllia sighed. "
    "\"Lady Euphie, wait!\" called Ilia. The Magicology lab smelled of mana crystals. "
    "Will you come? Rose petals fell."
)

ANILIST = {
    "data": {
        "Media": {
            "siteUrl": "https://anilist.co/manga/1",
            "title": {"romaji": "Tensei Oujo", "english": "The Magical Revolution", "native": "転生王女"},
            "synonyms": [],
            "description": "A princess loves magic.<br>~!She becomes queen.!~",
            "characters": {
                "edges": [
                    {"role": "MAIN", "node": {"name": {"full": "Anisphia Wynn Palettia", "native": "アニスフィア",
                                                       "alternative": ["Anis"]},
                                              "gender": "Female", "description": "__Height:__ 160 cm\nA princess. ~!Secret!~"}},
                    {"role": "MAIN", "node": {"name": {"full": "Euphyllia Magenta", "alternative": ["Euphie"]},
                                              "gender": "Female", "description": ""}},
                    {"role": "SUPPORTING", "node": {"name": {"full": "Algard Von Palettia", "alternative": []},
                                                    "gender": "Male", "description": ""}},
                ]
            },
        }
    }
}


class FakeResponse:
    def __init__(self, data, status: int = 200) -> None:  # noqa: ANN001
        self._data = data
        self.status_code = status
        self.headers: dict[str, str] = {}

    def json(self):  # noqa: ANN201
        if self._data is None:
            raise ValueError("no json")
        return self._data

    def raise_for_status(self) -> None:
        if self.status_code >= 400:
            import requests

            raise requests.HTTPError(response=self)  # type: ignore[arg-type]


class FakeSession:
    def __init__(self) -> None:
        self.headers: dict[str, str] = {}
        self.calls: list[tuple[str, dict | None]] = []

    def post(self, url, json=None, timeout=None, headers=None):  # noqa: ANN001, ANN201, A002
        self.calls.append((url, json))
        if json["variables"]["format"] == "NOVEL":
            return FakeResponse(ANILIST)
        return FakeResponse({"data": {"Media": None}}, 404)

    def get(self, url, params=None, timeout=None):  # noqa: ANN001, ANN201
        self.calls.append((url, params))
        params = params or {}
        if "wikipedia" in url:
            if params.get("list") == "search":
                return FakeResponse({"query": {"search": [{"title": "The Magical Revolution of the Reincarnated Princess"}]}})
            return FakeResponse({"query": {"pages": [{"title": "The Magical Revolution", "extract": "A light novel series.",
                                                      "langlinks": [{"lang": "it", "title": "La rivoluzione magica"}]}]}})
        if "fandom.com" in url:
            if params.get("meta") == "siteinfo":
                return FakeResponse({"query": {"general": {"sitename": "Magical Revolution Wiki"}}})
            if params.get("list") == "categorymembers":
                cat = params["cmtitle"]
                if cat == "Category:Characters":
                    return FakeResponse({"query": {"categorymembers": [
                        {"title": "Ilia Coral"}, {"title": "Euphyllia Magenta"}, {"title": "Tilty Claret"}]}})
                if cat == "Category:Magic":
                    return FakeResponse({"query": {"categorymembers": [{"title": "Magicology"}, {"title": "Spirit Contract"}]}})
                return FakeResponse({"query": {"categorymembers": []}})
            if params.get("prop") == "revisions":
                pages = []
                for title in params["titles"].split("|"):
                    text = {
                        "Ilia Coral": "{{Infobox\n| gender = Female\n| alias = Ilia, the maid\n}}\n'''Ilia Coral''' is a maid.",
                        "Euphyllia Magenta": "{{Infobox\n| nickname = [[Euphie]]\n}}\nShe is a noble. Her magic is strong.",
                        "Magicology": "'''Magicology''' is the study of magic invented by [[Anisphia]].",
                    }.get(title, "")
                    pages.append({"title": title, "revisions": [{"slots": {"main": {"content": text}}}]})
                return FakeResponse({"query": {"pages": pages}})
        return FakeResponse(None, 404)


# ------------------------------------------------------------------- utilità
def test_clean_title():
    assert clean_title("The Magical Revolution: Volume 3 (Light Novel)") == "The Magical Revolution"
    assert clean_title("Tearmoon Empire Vol. 2") == "Tearmoon Empire"
    assert clean_title("Spice and Wolf") == "Spice and Wolf"


def test_strip_helpers():
    assert "Secret" not in strip_spoilers("A princess. ~!Secret!~")
    assert "Height" not in strip_spoilers("__Height:__ 160 cm\nA princess.")
    text = "{{Infobox\n| gender = Female\n}}\n'''Ilia''' is a [[Maid|maid]] of the [[Palace]].<ref>x</ref>"
    assert strip_wikitext(text) == "Ilia is a maid of the Palace."
    assert infobox_field(text, "sex", "gender") == "Female"
    assert norm_gender("[[Female]]") == "female" and norm_gender("Male (formerly)") == "male"
    assert norm_gender("Non-binary") == "unknown"


def test_filtered_keeps_only_book_names():
    ref = WebReference(characters=[WebCharacter("Anisphia Wynn Palettia", aliases=["Anis"]),
                                   WebCharacter("Algard Von Palettia"),
                                   WebCharacter("Will Turner"), WebCharacter("Rose Mary")],
                       terms=[WebTerm("Magicology"), WebTerm("Spirit Contract")])
    f = ref.filtered(BOOK)
    # «Will» e «Rose» compaiono solo a inizio frase: non sono nomi
    assert [c.name for c in f.characters] == ["Anisphia Wynn Palettia"]
    assert [x.name for x in f.terms] == ["Magicology"]


# -------------------------------------------------------------------- fonti
def test_gather_all_sources(tmp_path):
    session = FakeSession()
    lookup = WebLookup(session=session, cache_dir=tmp_path)  # type: ignore[arg-type]
    ref = lookup.gather("The Magical Revolution Vol. 1", "it", BOOK, wiki_url="https://magical-revolution.fandom.com/wiki/Main")
    assert ref.series_title == "The Magical Revolution"
    assert ref.local_title == "La rivoluzione magica"
    assert "queen" not in ref.summary  # spoiler tolto
    names = {c.name: c for c in ref.characters}
    assert names["Anisphia Wynn Palettia"].gender == "female"
    assert "Euphie" in names["Euphyllia Magenta"].aliases  # AniList + Fandom uniti
    assert names["Ilia Coral"].gender == "female" and names["Ilia Coral"].source == "Fandom"
    assert "Tilty Claret" not in names  # non compare nel libro
    assert [x.name for x in ref.terms] == ["Magicology"]
    assert any("fandom.com" in s for s in ref.sources)
    # seconda ricerca: tutto dalla cache, nessuna richiesta
    n = len(session.calls)
    lookup.gather("The Magical Revolution Vol. 1", "it", BOOK, wiki_url="https://magical-revolution.fandom.com/wiki/Main")
    assert len(session.calls) == n


def test_fandom_api_url():
    assert WebLookup.fandom_api("https://x.fandom.com/wiki/Main_Page") == "https://x.fandom.com/api.php"
    assert WebLookup.fandom_api("https://x.fandom.com/it/wiki/Pagina") == "https://x.fandom.com/it/api.php"
    assert WebLookup.fandom_api("tearmoon") == "https://tearmoon.fandom.com/api.php"


def test_source_failure_does_not_stop_others(tmp_path):
    import requests

    class Broken(FakeSession):
        def post(self, *a, **k):  # noqa: ANN002, ANN003, ANN201
            raise requests.ConnectionError("offline")

    ref = WebLookup(session=Broken(), cache_dir=tmp_path).gather(  # type: ignore[arg-type]
        "The Magical Revolution", "it", BOOK, wiki_url="magical-revolution")
    assert ref.local_title == "La rivoluzione magica"
    assert {c.name for c in ref.characters} == {"Ilia Coral", "Euphyllia Magenta"}


# -------------------------------------------------------------- applicazione
def test_apply_reference_never_overwrites_user_data():
    ctx = StoryContext(characters=[Character("Anis", gender="unknown"), Character("Euphyllia", gender="male", note="mio")])
    ref = WebReference(
        characters=[WebCharacter("Anisphia Wynn Palettia", aliases=["Anis"], gender="female", source="AniList"),
                    WebCharacter("Euphyllia Magenta", gender="female", source="AniList"),
                    WebCharacter("Ilia Coral", gender="female", source="Fandom")],
        sources=["https://anilist.co/manga/1"],
    )
    ctx, added, completed = apply_reference(ctx, ref)
    by = {c.name: c for c in ctx.characters}
    assert by["Anis"].gender == "female" and "Anisphia Wynn Palettia" in by["Anis"].aliases
    assert by["Euphyllia"].gender == "male" and by["Euphyllia"].note == "mio"  # scelta dell'utente rispettata
    assert by["Ilia Coral"].source == "Fandom"
    assert added == 1 and completed == 2
    assert ctx.web_sources == ["https://anilist.co/manga/1"]
    # i nuovi campi sopravvivono al salvataggio
    again = StoryContext.from_dict(json.loads(json.dumps(ctx.to_dict())))
    assert again.characters[-1].source == "Fandom" and again.web_sources == ctx.web_sources


def test_render_respects_budget():
    ref = WebReference(series_title="S", local_title="T", summary="x " * 400,
                       characters=[WebCharacter(f"Name{i}", gender="male", description="d " * 100) for i in range(50)],
                       terms=[WebTerm(f"Term{i}", "desc") for i in range(50)])
    out = ref.render("Italian", max_chars=1500)
    assert len(out) <= 1500
    assert out.startswith("Series: S") and "Official Italian title" in out


def test_analyze_story_receives_reference():
    class Capture(LLMClient):
        name = "capture"

        def __init__(self) -> None:
            self.messages: list = []

        def chat(self, messages, params, cancel=None, on_token=None) -> str:  # noqa: ANN001
            self.messages = messages
            return json.dumps({"point_of_view": "third_person",
                               "characters": [{"name": "Anisphia", "gender": "female"}],
                               "terms": {"Magicology": "Magicologia"}})

    client = Capture()
    ctx = analyze_story(client, "Book", "excerpt", "Italian", reference="Series: The Magical Revolution")
    assert "REFERENCE" in client.messages[1]["content"] and "Magical Revolution" in client.messages[1]["content"]
    assert "later volumes" in client.messages[0]["content"]
    assert ctx.terms == {"Magicology": "Magicologia"}
    analyze_story(client, "Book", "excerpt", "Italian")
    assert "REFERENCE" not in client.messages[1]["content"]
