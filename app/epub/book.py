"""Lettura e scrittura EPUB a basso livello (zip + OPF).

Il file originale viene copiato voce per voce: vengono sostituiti solo i documenti
tradotti e la lingua nei metadati. In questo modo immagini, CSS, font, TOC e
struttura restano identici all'originale (al contrario di ebooklib, che riscrive
tutto il pacchetto e talvolta lo rovina).
"""

from __future__ import annotations

import hashlib

from dataclasses import dataclass, field
from datetime import UTC, datetime
import logging
import posixpath
from pathlib import Path
import re
import shutil
from urllib.parse import unquote
import zipfile

from lxml import etree

log = logging.getLogger(__name__)

NS_CONTAINER = "urn:oasis:names:tc:opendocument:xmlns:container"
NS_OPF = "http://www.idpf.org/2007/opf"
NS_DC = "http://purl.org/dc/elements/1.1/"

XHTML_TYPES = {"application/xhtml+xml", "text/html", "application/xml+xhtml"}
NCX_TYPE = "application/x-dtbncx+xml"


class EpubError(Exception):
    pass


def _fixed_name(info: zipfile.ZipInfo) -> str:
    """Nome della voce: i nomi non ASCII senza il flag UTF-8 (bit 0x800) vengono letti da zipfile come
    cp437, ma quasi sempre sono UTF-8 scritto da strumenti che non impostano il flag."""
    name = info.filename
    if info.flag_bits & 0x800 or name.isascii():
        return name
    try:
        return name.encode("cp437").decode("utf-8")
    except (UnicodeEncodeError, UnicodeDecodeError):
        return name


def open_zip(path: Path) -> zipfile.ZipFile:
    """Apre l'archivio correggendo i nomi non UTF-8 (vedi _fixed_name). ``orig_filename`` resta quello
    grezzo, così zipfile riesce ancora a confrontarlo con l'intestazione locale in lettura."""
    zf = zipfile.ZipFile(path)
    for info in zf.infolist():
        fixed = _fixed_name(info)
        if fixed != info.filename:
            if zf.NameToInfo.get(info.filename) is info:
                del zf.NameToInfo[info.filename]
            info.filename = fixed
            zf.NameToInfo[fixed] = info
    return zf


@dataclass(slots=True)
class ManifestItem:
    item_id: str
    href: str  # percorso completo dentro lo zip
    media_type: str
    properties: str = ""


@dataclass(slots=True)
class BookMetadata:
    title: str = ""
    author: str = ""
    language: str = ""
    publisher: str = ""
    series: str = ""
    description: str = ""  # dc:description (spesso HTML con escape: «<p>…</p>»)
    identifier: str = ""  # identificatore univoco del pacchetto (ISBN, UUID, URN…)


@dataclass(slots=True)
class EpubBook:
    path: Path
    opf_path: str
    metadata: BookMetadata
    manifest: dict[str, ManifestItem]
    spine: list[str]
    cover_href: str | None = None
    _names: list[str] = field(default_factory=list)
    # voci della spine il cui file non esiste nell'archivio (href, o «#idref» se manca nel manifest)
    missing_spine: list[str] = field(default_factory=list)

    # ------------------------------------------------------------------ open
    @classmethod
    def open(cls, path: Path) -> EpubBook:
        path = Path(path)
        if not zipfile.is_zipfile(path):
            raise EpubError("Il file non è un EPUB valido (non è un archivio zip).")
        with open_zip(path) as zf:
            names = zf.namelist()
            check_drm(zf, names)
            opf_path = cls._find_opf(zf, names)
            opf_root = _parse_xml(zf.read(opf_path))
        opf_dir = posixpath.dirname(opf_path)

        manifest: dict[str, ManifestItem] = {}
        for item in opf_root.iter(f"{{{NS_OPF}}}item"):
            href = item.get("href")
            item_id = item.get("id")
            if not href or not item_id:
                continue
            full = posixpath.normpath(posixpath.join(opf_dir, unquote(href)))
            manifest[item_id] = ManifestItem(
                item_id=item_id,
                href=full,
                media_type=(item.get("media-type") or "").strip().lower(),
                properties=item.get("properties") or "",
            )

        spine: list[str] = []
        missing_spine: list[str] = []
        known = set(names)
        for ref in opf_root.iter(f"{{{NS_OPF}}}itemref"):
            idref = ref.get("idref", "")
            if idref not in manifest:
                missing_spine.append(f"#{idref}")
                continue
            spine.append(idref)
            if manifest[idref].href not in known:
                missing_spine.append(manifest[idref].href)
        if missing_spine:
            log.warning("Voci della spine senza file nell'EPUB: %s", ", ".join(missing_spine))

        metadata = cls._read_metadata(opf_root)
        cover = cls._find_cover(opf_root, manifest, names)
        return cls(
            path=path,
            opf_path=opf_path,
            metadata=metadata,
            manifest=manifest,
            spine=spine,
            cover_href=cover,
            _names=names,
            missing_spine=missing_spine,
        )

    @staticmethod
    def _find_opf(zf: zipfile.ZipFile, names: list[str]) -> str:
        if "META-INF/container.xml" in names:
            root = _parse_xml(zf.read("META-INF/container.xml"))
            for rootfile in root.iter(f"{{{NS_CONTAINER}}}rootfile"):
                full = rootfile.get("full-path")
                if full and full in names:
                    return full
        for name in names:
            if name.lower().endswith(".opf"):
                return name
        raise EpubError("File OPF non trovato: EPUB danneggiato.")

    @staticmethod
    def _read_metadata(opf_root: etree._Element) -> BookMetadata:
        def first(tag: str) -> str:
            el = opf_root.find(f".//{{{NS_DC}}}{tag}")
            return (el.text or "").strip() if el is not None and el.text else ""

        identifier = ""
        unique = opf_root.get("unique-identifier") if opf_root.tag == f"{{{NS_OPF}}}package" else None
        ids = list(opf_root.iter(f"{{{NS_DC}}}identifier"))
        chosen = next((el for el in ids if unique and el.get("id") == unique), ids[0] if ids else None)
        if chosen is not None and chosen.text:
            identifier = chosen.text.strip()
        series = ""
        for meta in opf_root.iter(f"{{{NS_OPF}}}meta"):
            if meta.get("name") == "calibre:series":
                series = meta.get("content", "")
            elif meta.get("property") == "belongs-to-collection" and meta.text:
                series = meta.text.strip()
        return BookMetadata(
            title=first("title"),
            author=first("creator"),
            language=first("language"),
            publisher=first("publisher"),
            series=series,
            description=first("description"),
            identifier=identifier,
        )

    @staticmethod
    def _find_cover(opf_root: etree._Element, manifest: dict[str, ManifestItem], names: list[str]) -> str | None:
        for item in manifest.values():
            if "cover-image" in item.properties.split():
                return item.href
        for meta in opf_root.iter(f"{{{NS_OPF}}}meta"):
            if meta.get("name") == "cover":
                ref = manifest.get(meta.get("content", ""))
                if ref and ref.media_type.startswith("image/"):
                    return ref.href
        images = [i for i in manifest.values() if i.media_type.startswith("image/")]
        for item in images:
            if "cover" in item.href.lower():
                return item.href
        return images[0].href if images else None

    # ----------------------------------------------------------------- query
    @property
    def fingerprint(self) -> str:
        """Impronta breve del libro: identificatore univoco dell'OPF, altrimenti titolo, autore e lingua.

        Due volumi con lo stesso nome di file (es. «Titolo - Autore.epub» in cartelle diverse) hanno impronte
        diverse; lo stesso libro spostato in un'altra cartella mantiene la sua."""
        m = self.metadata
        material = m.identifier.strip() or "|".join((m.title.strip(), m.author.strip(), m.language.strip()))
        if not material.strip("|"):
            material = self.path.name
        return hashlib.sha1(material.casefold().encode("utf-8")).hexdigest()[:8]

    @property
    def book_key(self) -> str:
        """Chiave del libro per contesto, glossario e memoria: nome del file + impronta («Magirevo v01_3fa2c1d0»)."""
        return f"{self.path.stem}_{self.fingerprint}"

    def read(self, name: str) -> bytes:
        with open_zip(self.path) as zf:
            return zf.read(name)

    def cover_bytes(self) -> bytes | None:
        if not self.cover_href or self.cover_href not in self._names:
            return None
        try:
            return self.read(self.cover_href)
        except KeyError:
            return None

    def text_documents(self) -> list[ManifestItem]:
        """Documenti XHTML in ordine di lettura (spine), poi gli altri (nav, toc...)."""
        ordered: list[ManifestItem] = []
        seen: set[str] = set()
        for idref in self.spine:
            item = self.manifest[idref]
            if item.media_type in XHTML_TYPES and item.href in self._names:
                ordered.append(item)
                seen.add(item.href)
        for item in self.manifest.values():
            if item.media_type in XHTML_TYPES and item.href not in seen and item.href in self._names:
                ordered.append(item)
                seen.add(item.href)
        return ordered

    def ncx_document(self) -> ManifestItem | None:
        for item in self.manifest.values():
            if item.media_type == NCX_TYPE and item.href in self._names:
                return item
        return None

    def image_count(self) -> int:
        return sum(1 for i in self.manifest.values() if i.media_type.startswith("image/"))

    # ------------------------------------------------------------------ save
    def save(
        self,
        destination: Path,
        replacements: dict[str, bytes],
        language_code: str | None = None,
        title: str | None = None,
        contributor: str | None = None,
        description: str | None = None,
    ) -> None:
        """Scrive un nuovo EPUB copiando l'originale e sostituendo i documenti indicati."""
        destination = Path(destination)
        destination.parent.mkdir(parents=True, exist_ok=True)
        tmp = destination.with_suffix(destination.suffix + ".tmp")
        try:
            with open_zip(self.path) as src, zipfile.ZipFile(tmp, "w") as dst:
                # Lo standard richiede "mimetype" come prima voce, non compressa.
                dst.writestr(zipfile.ZipInfo("mimetype"), b"application/epub+zip", compress_type=zipfile.ZIP_STORED)
                written = {"mimetype"}
                for entry in src.infolist():
                    name = entry.filename
                    if name in written:
                        if name != "mimetype":
                            log.warning("Voce duplicata nell'EPUB ignorata: %s", name)
                        continue
                    written.add(name)
                    info = src.getinfo(name)  # con nomi duplicati zipfile legge l'ultima voce: la stessa qui
                    data = replacements.get(name)
                    modified = data is not None
                    if data is None and name == self.opf_path and (language_code or title or contributor or description):
                        data = src.read(info)
                        if language_code:
                            data = _set_opf_language(data, language_code)
                        if title:
                            data = _set_opf_title(data, title)
                        if description:
                            data = _set_opf_description(data, description)
                        if contributor:
                            data = _add_opf_contributor(data, contributor)
                        modified = True
                    # nome corretto (UTF-8): zipfile imposta da sé il flag 0x800 per i nomi non ASCII
                    new_info = zipfile.ZipInfo(name, date_time=info.date_time)
                    new_info.external_attr = info.external_attr
                    new_info.comment = info.comment
                    if info.is_dir():
                        compress = zipfile.ZIP_STORED
                    elif modified:
                        compress = zipfile.ZIP_DEFLATED
                    elif info.compress_type in (zipfile.ZIP_STORED, zipfile.ZIP_DEFLATED):
                        compress = info.compress_type  # le immagini STORED restano STORED
                    else:
                        compress = zipfile.ZIP_DEFLATED  # bzip2/lzma: non supportati dai lettori EPUB
                    new_info.compress_type = compress
                    if modified:
                        dst.writestr(new_info, data, compress_type=compress)
                    else:
                        # contenuto copiato a flusso: identico byte per byte, senza caricarlo tutto in memoria
                        new_info.file_size = info.file_size
                        with src.open(info) as fin, dst.open(new_info, "w", force_zip64=info.file_size > 0x7FFFFFFF) as fout:
                            shutil.copyfileobj(fin, fout, 1 << 20)
            tmp.replace(destination)
        except BaseException:
            tmp.unlink(missing_ok=True)
            raise
        log.info("EPUB salvato: %s", destination)


# Offuscamento dei font previsto dallo standard EPUB (non è DRM: il testo resta leggibile).
FONT_OBFUSCATION = {"http://www.idpf.org/2008/embedding", "http://ns.adobe.com/pdf/enc#RC"}
# File presenti solo nei libri con DRM (Adobe ADEPT, Apple FairPlay, Barnes & Noble, Readium LCP).
DRM_MARKERS = ("META-INF/rights.xml", "META-INF/sinf.xml", "META-INF/license.lcpl")


class DrmProtectedError(EpubError):
    """EPUB protetto da DRM: ShioriShift non lo apre e non aggira la protezione."""


def check_drm(zf: zipfile.ZipFile, names: list[str]) -> None:
    """Rifiuta gli EPUB con DRM. ShioriShift non rimuove né aggira alcuna protezione."""
    from app.i18n import t

    message = t("Questo EPUB è protetto da DRM. ShioriShift non rimuove né aggira le protezioni dei libri: "
                "può tradurre solo EPUB senza DRM.")
    lower = {n.lower() for n in names}
    if any(marker.lower() in lower for marker in DRM_MARKERS):
        raise DrmProtectedError(message)
    if "META-INF/encryption.xml" not in names:
        return
    try:
        root = _parse_xml(zf.read("META-INF/encryption.xml"))
    except EpubError:
        return
    for method in root.iter("{http://www.w3.org/2001/04/xmlenc#}EncryptionMethod"):
        if (method.get("Algorithm") or "").strip() not in FONT_OBFUSCATION:
            raise DrmProtectedError(message)


def _parse_xml(data: bytes) -> etree._Element:
    parser = etree.XMLParser(recover=True, resolve_entities=False, huge_tree=True)
    root = etree.fromstring(data, parser)
    if root is None:
        raise EpubError("XML non leggibile nel pacchetto EPUB.")
    return root


def _set_opf_title(data: bytes, title: str) -> bytes:
    """Sostituisce il titolo principale (il primo dc:title) nell'OPF."""
    try:
        parser = etree.XMLParser(recover=True, resolve_entities=False, remove_blank_text=False)
        tree = etree.fromstring(data, parser).getroottree()
        el = tree.getroot().find(f".//{{{NS_DC}}}title")
        if el is None:
            return data
        el.text = title
        return etree.tostring(tree, xml_declaration=True, encoding="utf-8")
    except Exception as exc:  # pragma: no cover - mai bloccare il salvataggio per il titolo
        log.warning("Impossibile aggiornare il titolo nell'OPF: %s", exc)
        return data


def _set_opf_description(data: bytes, description: str) -> bytes:
    """Sostituisce il testo della prima dc:description nell'OPF (il markup HTML resta come testo con escape)."""
    try:
        parser = etree.XMLParser(recover=True, resolve_entities=False, remove_blank_text=False)
        tree = etree.fromstring(data, parser).getroottree()
        el = tree.getroot().find(f".//{{{NS_DC}}}description")
        if el is None:
            return data
        for child in list(el):  # una descrizione con elementi XML veri diventa testo semplice
            el.remove(child)
        el.text = description
        return etree.tostring(tree, xml_declaration=True, encoding="utf-8")
    except Exception as exc:  # pragma: no cover - mai bloccare il salvataggio per la descrizione
        log.warning("Impossibile aggiornare la descrizione nell'OPF: %s", exc)
        return data


def _ensure_opf_prefix(data: bytes) -> bytes:
    """Dichiara ``xmlns:opf`` su <package> se manca, così gli attributi opf:role/opf:file-as non
    vengono serializzati con un prefisso inventato (``ns0``)."""
    m = re.search(rb"<(?:[A-Za-z_][\w.-]*:)?package\b", data)
    if m is None or re.search(rb"xmlns:opf\s*=", data[: data.find(b">", m.end()) + 1]):
        return data
    return data[: m.end()] + f' xmlns:opf="{NS_OPF}"'.encode() + data[m.end() :]


def _add_opf_contributor(data: bytes, name: str, role: str = "trl") -> bytes:
    """Aggiunge un dc:contributor (ruolo MARC «trl» = traduttore) se non c'è già."""
    try:
        parser = etree.XMLParser(recover=True, resolve_entities=False, remove_blank_text=False)
        tree = etree.fromstring(data, parser).getroottree()
        root = tree.getroot()
        if not (root.get("version") or "").startswith("3") and root.nsmap.get("opf") != NS_OPF:
            # EPUB 2: serve il prefisso «opf» per opf:role
            if "opf" in root.nsmap:
                log.warning("Prefisso «opf» già usato per un altro namespace nell'OPF")
            else:
                tree = etree.fromstring(_ensure_opf_prefix(data), parser).getroottree()
                root = tree.getroot()
        metadata = root.find(f"{{{NS_OPF}}}metadata")
        if metadata is None:
            metadata = root.find("metadata")
        if metadata is None:
            return data
        if any((el.text or "").strip() == name for el in metadata.iter(f"{{{NS_DC}}}contributor")):
            return data
        el = etree.SubElement(metadata, f"{{{NS_DC}}}contributor")
        el.text = name
        el.tail = "\n"
        if (root.get("version") or "").startswith("3"):
            el.set("id", "shiorishift-trl")
            meta = etree.SubElement(metadata, f"{{{NS_OPF}}}meta", refines="#shiorishift-trl", property="role",
                                    scheme="marc:relators")
            meta.text = role
            meta.tail = "\n"
        else:
            el.set(f"{{{NS_OPF}}}role", role)
        return etree.tostring(tree, xml_declaration=True, encoding="utf-8")
    except Exception as exc:  # pragma: no cover - mai bloccare il salvataggio per il credito
        log.warning("Impossibile aggiungere il traduttore nell'OPF: %s", exc)
        return data


XML_LANG = "{http://www.w3.org/XML/1998/namespace}lang"


def _same_lang(value: str | None, source: str) -> bool:
    v, s = (value or "").strip().lower(), source.strip().lower()
    return bool(v) and bool(s) and (v == s or v.split("-")[0] == s.split("-")[0])


def _set_opf_language(data: bytes, code: str, now: datetime | None = None) -> bytes:
    """Lingua del libro tradotto: il primo dc:language diventa ``code`` e gli altri vengono tolti; il
    xml:lang di dc:title (se era la lingua di partenza) e dcterms:modified (EPUB 3) vengono aggiornati."""
    try:
        parser = etree.XMLParser(recover=True, resolve_entities=False, remove_blank_text=False)
        tree = etree.fromstring(data, parser).getroottree()
        root = tree.getroot()
        languages = list(root.iter(f"{{{NS_DC}}}language"))
        if not languages:
            return data
        source = (languages[0].text or "").strip()
        languages[0].text = code
        for el in languages[1:]:
            parent = el.getparent()
            if parent is not None:
                prev = el.getprevious()
                # toglie anche l'a capo che precedeva l'elemento rimosso
                if prev is not None and prev.tail is not None and not prev.tail.strip() and el.tail is not None:
                    prev.tail = el.tail
                parent.remove(el)
        if source:
            for title in root.iter(f"{{{NS_DC}}}title"):
                if _same_lang(title.get(XML_LANG), source):
                    title.set(XML_LANG, code)
        if root.get(XML_LANG):
            root.set(XML_LANG, code)
        if (root.get("version") or "").startswith("3"):
            stamp = (now or datetime.now(UTC)).strftime("%Y-%m-%dT%H:%M:%SZ")
            modified = next((m for m in root.iter(f"{{{NS_OPF}}}meta") if m.get("property") == "dcterms:modified"), None)
            if modified is None:
                metadata = root.find(f"{{{NS_OPF}}}metadata")
                if metadata is not None:
                    modified = etree.SubElement(metadata, f"{{{NS_OPF}}}meta", property="dcterms:modified")
                    modified.tail = "\n"
            if modified is not None:
                modified.text = stamp
        return etree.tostring(tree, xml_declaration=True, encoding="utf-8")
    except Exception as exc:  # pragma: no cover - mai bloccare il salvataggio per la lingua
        log.warning("Impossibile aggiornare la lingua nell'OPF: %s", exc)
        return data
