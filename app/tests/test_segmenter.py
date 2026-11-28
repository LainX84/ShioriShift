from app.epub.segmenter import XhtmlDocument, check_tags, parse_tagged

DOC = b"""<?xml version="1.0" encoding="utf-8"?>
<!DOCTYPE html>
<html xmlns="http://www.w3.org/1999/xhtml" xmlns:epub="http://www.idpf.org/2007/ops" lang="en" xml:lang="en">
<head><title>Chapter One</title></head>
<body>
<h1 class="t">Chapter&nbsp;1</h1>
<p class="a"><a id="page-2"></a>I love <em>magic</em> and <b>big <i>spells</i></b>.<br/>New line</p>
<p><em>Whole italic paragraph.</em></p>
<div>Loose text<p>Inner paragraph</p></div>
<p>* * *</p>
<p><span class="x"><img src="a.jpg" alt=""/></span></p>
</body></html>"""


def test_segments_and_tags():
    doc = XhtmlDocument("c.xhtml", DOC)
    sources = [s.source for s in doc.segments]
    assert "Chapter One" in sources
    assert "Chapter 1" in sources
    assert "<x1/>I love <t2>magic</t2> and <t3>big <t4>spells</t4></t3>.<x5/>New line" in sources
    assert "Whole italic paragraph." in sources  # tag esterno rimosso dal prompt
    assert "Loose text" in sources and "Inner paragraph" in sources
    assert not any("* * *" == s for s in sources)  # niente lettere: saltato


def test_roundtrip_identity():
    doc = XhtmlDocument("c.xhtml", DOC)
    before = doc.serialize()
    for s in doc.segments:
        assert doc.apply(s, s.source) == []
    assert doc.serialize() == before


def test_apply_translation_keeps_attributes():
    doc = XhtmlDocument("c.xhtml", DOC)
    seg = next(s for s in doc.segments if "magic" in s.source)
    warnings = doc.apply(seg, "<x1/>Amo la <t2>magia</t2> e i <t3>grandi <t4>incantesimi</t4></t3>.<x5/>Nuova riga")
    assert warnings == []
    out = doc.serialize().decode()
    assert '<p class="a"><a id="page-2"/>Amo la <em>magia</em> e i <b>grandi <i>incantesimi</i></b>.<br/>Nuova riga</p>' in out
    doc.set_language("it")
    assert 'lang="it"' in doc.serialize().decode()


def test_wrapped_paragraph_is_rewrapped():
    doc = XhtmlDocument("c.xhtml", DOC)
    seg = next(s for s in doc.segments if s.source == "Whole italic paragraph.")
    doc.apply(seg, "Paragrafo tutto in corsivo.")
    assert "<p><em>Paragrafo tutto in corsivo.</em></p>" in doc.serialize().decode()


def test_check_tags_detects_problems():
    doc = XhtmlDocument("c.xhtml", DOC)
    seg = next(s for s in doc.segments if "magic" in s.source)
    ok = "<x1/>Amo la <t2>magia</t2> e <t3>grandi <t4>incantesimi</t4></t3>.<x5/>Riga"
    assert check_tags(ok, seg.tag_ids, seg.refs) is None
    assert check_tags(ok.replace("<t2>", "").replace("</t2>", ""), seg.tag_ids, seg.refs)
    assert check_tags(ok.replace("</t4></t3>", "</t3></t4>"), seg.tag_ids, seg.refs)
    assert check_tags(ok + "<t9>x</t9>", seg.tag_ids, seg.refs)


def test_lenient_parse_never_fails():
    doc = XhtmlDocument("c.xhtml", DOC)
    seg = next(s for s in doc.segments if "magic" in s.source)
    nodes, problems = parse_tagged("Amo la <t2>magia</t3> <t7>e</t7> basta", seg.refs)
    assert problems
    doc.apply(seg, "Amo la <t2>magia</t3> <t7>e</t7> basta")
    out = doc.serialize().decode()
    assert 'id="page-2"' in out and "<br/>" in out  # elementi vuoti reinseriti
