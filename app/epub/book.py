"""Lettura e scrittura EPUB a basso livello (zip + OPF).

Il file originale viene copiato voce per voce: vengono sostituiti solo i documenti
tradotti e la lingua nei metadati. In questo modo immagini, CSS, font, TOC e
struttura restano identici all'originale (al contrario di ebooklib, che riscrive
tutto il pacchetto e talvolta lo rovina).
"""

from __future__ import annotations

from dataclasses import dataclass, field
import logging
import posixpath
from pathlib import Path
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


@dataclass(slots=True)
class EpubBook:
    path: Path
    opf_path: str
    metadata: BookMetadata
    manifest: dict[str, ManifestItem]
    spine: list[str]
    cover_href: str | None = None
    _names: list[str] = field(default_factory=list)

    # ------------------------------------------------------------------ open
    @classmethod
    def open(cls, path: Path) -> EpubBook:
        path = Path(path)
        if not zipfile.is_zipfile(path):
            raise EpubError("Il file non è un EPUB valido (non è un archivio zip).")
        with zipfile.ZipFile(path) as zf:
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

        spine = [
            ref.get("idref", "")
            for ref in opf_root.iter(f"{{{NS_OPF}}}itemref")
            if ref.get("idref") in manifest
        ]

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
    def read(self, name: str) -> bytes:
        with zipfile.ZipFile(self.path) as zf:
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
    ) -> None:
        """Scrive un nuovo EPUB copiando l'originale e sostituendo i documenti indicati."""
        destination = Path(destination)
        destination.parent.mkdir(parents=True, exist_ok=True)
        tmp = destination.with_suffix(destination.suffix + ".tmp")
        with zipfile.ZipFile(self.path) as src, zipfile.ZipFile(tmp, "w") as dst:
            # Lo standard richiede "mimetype" come prima voce, non compressa.
            dst.writestr(zipfile.ZipInfo("mimetype"), b"application/epub+zip", compress_type=zipfile.ZIP_STORED)
            for info in src.infolist():
                if info.filename == "mimetype":
                    continue
                data = replacements.get(info.filename)
                if data is None:
                    data = src.read(info.filename)
                    if info.filename == self.opf_path:
                        if language_code:
                            data = _set_opf_language(data, language_code)
                        if title:
                            data = _set_opf_title(data, title)
                        if contributor:
                            data = _add_opf_contributor(data, contributor)
                new_info = zipfile.ZipInfo(info.filename, date_time=info.date_time)
                new_info.external_attr = info.external_attr
                compress = zipfile.ZIP_STORED if info.is_dir() else zipfile.ZIP_DEFLATED
                dst.writestr(new_info, data, compress_type=compress)
        tmp.replace(destination)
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


def _add_opf_contributor(data: bytes, name: str, role: str = "trl") -> bytes:
    """Aggiunge un dc:contributor (ruolo MARC «trl» = traduttore) se non c'è già."""
    try:
        parser = etree.XMLParser(recover=True, resolve_entities=False, remove_blank_text=False)
        tree = etree.fromstring(data, parser).getroottree()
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


def _set_opf_language(data: bytes, code: str) -> bytes:
    try:
        parser = etree.XMLParser(recover=True, resolve_entities=False, remove_blank_text=False)
        tree = etree.fromstring(data, parser).getroottree()
        root = tree.getroot()
        changed = False
        for el in root.iter(f"{{{NS_DC}}}language"):
            el.text = code
            changed = True
        if root.get("{http://www.w3.org/XML/1998/namespace}lang"):
            root.set("{http://www.w3.org/XML/1998/namespace}lang", code)
        if not changed:
            return data
        return etree.tostring(tree, xml_declaration=True, encoding="utf-8")
    except Exception as exc:  # pragma: no cover - mai bloccare il salvataggio per la lingua
        log.warning("Impossibile aggiornare la lingua nell'OPF: %s", exc)
        return data
