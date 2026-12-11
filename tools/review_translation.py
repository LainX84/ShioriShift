"""Controlli meccanici su un EPUB tradotto, confrontato con l'originale.

Uso:
    python tools/review_translation.py ORIGINALE.epub TRADOTTO.epub [--pairs coppie.json]

Non modifica nulla. Stampa un riepilogo (struttura, risorse, metadati, segmenti
sospetti, varianti di onorifici, registro tu/Lei) e, con --pairs, salva le coppie
di paragrafi originale/traduzione per la lettura a campione.
Pensato per l'agente `translation-reviewer`; usa solo la libreria standard.
"""

from __future__ import annotations

import argparse
import collections
import hashlib
import json
import posixpath
import re
import sys
import zipfile
import xml.etree.ElementTree as ET

XHTML = "{http://www.w3.org/1999/xhtml}"
BLOCK_TAGS = {f"{XHTML}{t}" for t in ("p", "h1", "h2", "h3", "h4", "h5", "h6", "li", "td", "dt", "dd")}
IMG_TAGS = {f"{XHTML}img", "{http://www.w3.org/2000/svg}image"}
TEXT_EXT = (".xhtml", ".html", ".htm", ".opf", ".ncx")

EN_WORDS = set(
    "the and you that was with for this have not but what his her they she are be would there were been "
    "which their when said could about into just from your them then only more like than over because".split()
)
IT_WORDS = set("il la di che non è un una per con del della sono ma come lo le si gli mi ti ha era anche più ho se".split())
TU = re.compile(r"\b(tu|te|ti|tuo|tua|tuoi|tue|sei|hai|vuoi|puoi|stai|sai|devi|fai|dimmi|scusami)\b", re.I)
LEI = re.compile(r"\b(Lei|Le|Sua|Suo|Sue|Suoi|scappi|si sforzi|eccola|eccolo|vuole|mi scusi|venga|aspetti|guardi)\b")
ANGLICISMS = ["rumors", "rumor", "giovane lady", "okay", "meeting", "feeling", "location", "team"]
QUOTE_OPEN = ("“", '"', "«", "‘")


def _blocks(data: bytes) -> list[tuple[str, int]]:
    root = ET.fromstring(data)
    out = []
    for el in root.iter():
        if el.tag in BLOCK_TAGS:
            text = " ".join("".join(el.itertext()).split())
            imgs = sum(1 for e in el.iter() if e.tag in IMG_TAGS)
            out.append((text, imgs))
    return out


def _words(s: str) -> list[str]:
    return re.findall(r"[A-Za-zÀ-ÿ']+", s.lower())


def _language(z: zipfile.ZipFile) -> str:
    opf = next((n for n in z.namelist() if n.endswith(".opf")), None)
    if not opf:
        return "?"
    m = re.search(rb"<dc:language[^>]*>([^<]*)", z.read(opf))
    return m.group(1).decode() if m else "?"


def classify(src: str, tgt: str) -> str | None:
    if not src.strip():
        return None
    w = _words(tgt)
    if not tgt.strip():
        return "vuoto"
    if src == tgt and len(_words(src)) >= 3:
        return "identico"
    if w and sum(x in EN_WORDS for x in w) / len(w) > 0.15 and sum(x in IT_WORDS for x in w) < 2:
        return "lingua_sorgente_residua"
    if len(src) > 40 and not 0.6 <= len(tgt) / len(src) <= 1.9:
        return "lunghezza_anomala"
    if sorted(re.findall(r"\d+", src)) != sorted(re.findall(r"\d+", tgt)):
        return "numeri_diversi"
    return None


def main() -> int:
    ap = argparse.ArgumentParser(description=__doc__.splitlines()[0])
    ap.add_argument("original")
    ap.add_argument("translated")
    ap.add_argument("--pairs", help="salva le coppie di paragrafi in questo file JSON")
    ap.add_argument("--examples", type=int, default=8, help="esempi mostrati per categoria")
    args = ap.parse_args()

    zs, zt = zipfile.ZipFile(args.original), zipfile.ZipFile(args.translated)
    names_s = {n for n in zs.namelist() if not n.endswith("/")}
    names_t = {n for n in zt.namelist() if not n.endswith("/")}

    print("== Metadati")
    print(f"lingua: {_language(zs)} -> {_language(zt)}")

    print("\n== Risorse (immagini, font, css)")
    missing = sorted(n for n in names_s - names_t)
    extra = sorted(n for n in names_t - names_s)
    changed = [
        n for n in sorted(names_s & names_t)
        if not n.lower().endswith(TEXT_EXT) and not n.endswith("/")
        and hashlib.md5(zs.read(n)).digest() != hashlib.md5(zt.read(n)).digest()
    ]
    print(f"mancanti: {missing or 'nessuno'}\naggiunti: {extra or 'nessuno'}\nmodificati: {changed or 'nessuno'}")

    print("\n== Struttura (paragrafi per documento)")
    pairs: list[dict] = []
    for name in sorted(n for n in names_s if n.lower().endswith((".xhtml", ".html", ".htm"))):
        if name not in names_t:
            print(f"{posixpath.basename(name)}: MANCANTE nella traduzione")
            continue
        try:
            a, b = _blocks(zs.read(name)), _blocks(zt.read(name))
        except ET.ParseError as exc:
            print(f"{posixpath.basename(name)}: XML NON VALIDO ({exc})")
            continue
        flag = "" if len(a) == len(b) else "  <-- DIVERSO"
        if a or b:
            print(f"{posixpath.basename(name)}: {len(a)} -> {len(b)}{flag}")
        if len(a) == len(b):
            for i, ((s, si), (t, ti)) in enumerate(zip(a, b)):
                pairs.append({"doc": posixpath.basename(name), "i": i, "src": s, "tgt": t, "img": [si, ti]})

    print(f"\n== Segmenti sospetti (su {len(pairs)} coppie)")
    found = collections.defaultdict(list)
    for p in pairs:
        kind = classify(p["src"], p["tgt"])
        if kind is None and p["img"][0] != p["img"][1]:
            kind = "immagini_diverse"
        if kind:
            found[kind].append(p)
    if not found:
        print("nessuno")
    for kind, items in found.items():
        print(f"-- {kind}: {len(items)}")
        for p in items[: args.examples]:
            print(f"   [{p['doc']}#{p['i']}] {p['src'][:90]!r}\n      -> {p['tgt'][:90]!r}")

    print("\n== Resa dei titoli/onorifici (forma sorgente -> varianti nella traduzione)")
    src_all = " ".join(p["src"] for p in pairs)
    titled = collections.Counter(re.findall(r"\b(Lady|Lord|Miss|Mister|Mr\.|Mrs\.|Sir|Master|Princess|Prince)\s+([A-Z][a-z]+)", src_all))
    for (title, name), n in titled.most_common(12):
        variants: collections.Counter[str] = collections.Counter()
        for p in pairs:
            if f"{title} {name}" in p["src"]:
                for m in re.findall(rf"(\b[\wÀ-ÿ]+)\s+{name}\b", p["tgt"]):
                    variants[m.lower()] += 1  # la maiuscola a inizio frase non è una variante
        if not variants:
            continue
        flag = "  <-- INCOERENTE" if len([v for v, c in variants.items() if c >= 3]) > 1 else ""
        print(f"{title} {name} ({n}): {dict(variants.most_common(6))}{flag}")

    print("\n== Registro tu/Lei nei dialoghi rivolti a un personaggio con titolo")
    for (title, name), _ in titled.most_common(6):
        reg: collections.Counter[str] = collections.Counter()
        docs = collections.defaultdict(set)
        for p in pairs:
            if f"{title} {name}" not in p["src"] or not p["tgt"].startswith(QUOTE_OPEN):
                continue
            tu, lei = bool(TU.search(p["tgt"])), bool(LEI.search(p["tgt"]))
            k = "tu" if tu and not lei else "Lei" if lei and not tu else None
            if k:
                reg[k] += 1
                docs[k].add(p["doc"])
        if reg:
            flag = "  <-- MISTO (verifica chi parla)" if len(reg) > 1 else ""
            print(f"{title} {name}: {dict(reg)}{flag}")

    print("\n== Anglicismi e termini lasciati in originale")
    tgt_all = " ".join(p["tgt"] for p in pairs)
    for w in ANGLICISMS:
        n = len(re.findall(rf"\b{re.escape(w)}\b", tgt_all, re.I))
        if n:
            print(f"{w}: {n}")
    kept = collections.Counter(
        m for p in pairs for m in re.findall(r"\b([A-Z][a-z]+ [A-Z][a-z]+)\b", p["tgt"]) if m in p["src"]
    )
    print("coppie di parole maiuscole identiche all'originale (nomi propri o termini non tradotti):",
          dict(kept.most_common(10)))

    if args.pairs:
        with open(args.pairs, "w", encoding="utf-8") as fh:
            json.dump(pairs, fh, ensure_ascii=False)
        print(f"\nCoppie salvate in {args.pairs}")
    return 0


if __name__ == "__main__":
    sys.exit(main())
