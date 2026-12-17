"""The words in an attachment: a document's text, a photo's, or what a recording says.

Each reader takes the file's bytes (or, for a recording too big to hold, its path) and
returns its words, or raises Unreadable saying why not. They block: the worker runs them
in a thread. Nothing here leaves the computer.
"""
from __future__ import annotations

import html
import io
import re
import zipfile
from pathlib import Path

from memoreei.attachments.store import AUDIO, DOCUMENT, IMAGE, VIDEO

MAX_CHARS = 200_000  # a book is welcome; its first 200k characters are what's searched


class Unreadable(Exception):
    """Nothing could be read from this attachment, and trying again won't change that."""


class NotNow(Exception):
    """This attachment can't be read here yet (no OCR, the speech model not downloaded);
    it's tried again at a later sync."""


def words(kind: str, mime: str, name: str | None, data: bytes | None, path: Path | None = None) -> tuple[str, str]:
    """(text, how it was read) for one attachment."""
    if kind == IMAGE:
        from memoreei.attachments import ocr

        return ocr.read_image(_bytes(data, path)), ocr.engine_name()
    if kind in (VIDEO, AUDIO):
        from memoreei.attachments import speech

        return speech.transcribe(data, path), speech.engine_name()
    if kind == DOCUMENT:
        return document(mime, name, _bytes(data, path)), "text"
    raise Unreadable("not a kind of file memoreei reads")


def _bytes(data: bytes | None, path: Path | None) -> bytes:
    if data is not None:
        return data
    if path is None:
        raise Unreadable("no file")
    return path.read_bytes()


def _cap(text: str) -> str:
    text = re.sub(r"[ \t\r\f\v]+", " ", text)
    text = re.sub(r" ?\n ?", "\n", text)
    text = re.sub(r"\n\s*\n\s*(\n\s*)+", "\n\n", text).strip()
    return text[:MAX_CHARS]


def document(mime: str, name: str | None, data: bytes) -> str:
    """A document's text. PDFs whose pages are pictures (a scan) are read with OCR."""
    suffix = Path(name or "").suffix.lower()
    if mime == "application/pdf" or suffix == ".pdf":
        return _cap(pdf(data))
    if suffix in (".docx", ".pptx", ".xlsx", ".odt", ".odp", ".ods", ".pages") or "openxmlformats" in mime \
            or "opendocument" in mime or "pages" in mime:
        return _cap(office(data))
    if mime in ("application/rtf", "text/rtf") or suffix == ".rtf":
        return _cap(rtf(data.decode("latin-1", errors="replace")))
    if mime in ("text/html", "application/xhtml+xml") or suffix in (".html", ".htm"):
        return _cap(strip_html(_decode(data)))
    if mime.startswith("text/") or mime in ("application/json", "application/xml"):
        return _cap(_decode(data))
    if mime in ("application/msword", "application/vnd.ms-excel", "application/vnd.ms-powerpoint"):
        return _cap(_legacy_office(data))
    raise Unreadable(f"memoreei can't read {mime or 'this kind of file'} yet")


def _decode(data: bytes) -> str:
    for encoding in ("utf-8-sig", "utf-16"):
        try:
            text = data.decode(encoding)
            if "\x00" not in text:
                return text
        except UnicodeDecodeError:
            continue
    return data.decode("latin-1", errors="replace")


def pdf(data: bytes) -> str:
    try:
        from pypdf import PdfReader
        from pypdf.errors import PdfReadError
    except ImportError as exc:  # pragma: no cover - a dependency
        raise NotNow("pypdf isn't installed") from exc
    try:
        reader = PdfReader(io.BytesIO(data))
        if reader.is_encrypted:
            try:
                reader.decrypt("")
            except Exception as exc:
                raise Unreadable("the PDF has a password") from exc
        pages: list[str] = []
        scanned: list[int] = []
        total = 0
        for i, page in enumerate(reader.pages):
            try:
                text = page.extract_text() or ""
            except Exception:
                text = ""
            if len(text.strip()) < 20:
                scanned.append(i)
            pages.append(text)
            total += len(text)
            if total > MAX_CHARS:
                break
    except (PdfReadError, ValueError, KeyError, TypeError) as exc:
        raise Unreadable(f"the PDF couldn't be read ({exc})") from exc
    if scanned:
        _ocr_pages(reader, scanned, pages)
    return "\n\n".join(p for p in pages if p.strip())


def _ocr_pages(reader: object, page_numbers: list[int], pages: list[str]) -> None:
    """A scanned page is a picture: read the pictures on it, where there's OCR here."""
    from memoreei.attachments import ocr

    if not ocr.available():
        return
    for i in page_numbers[:50]:
        found: list[str] = []
        try:
            for image in reader.pages[i].images:  # type: ignore[attr-defined]
                if len(image.data) < 10_000:
                    continue  # a logo or a rule, not a page
                try:
                    found.append(ocr.read_image(image.data))
                except Exception:
                    continue
        except Exception:
            continue
        if found:
            pages[i] = (pages[i] + "\n" + "\n".join(found)).strip()


_XML_TAGS = re.compile(r"<[^>]+>")
_PARAGRAPH_ENDS = re.compile(r"</(w:p|a:p|text:p|text:h|row|si|table:table-row)>|<(w:br|w:tab|text:line-break|text:tab)[^>]*/>")

_OFFICE_PARTS = re.compile(
    r"^(word/(document|header\d*|footer\d*|footnotes|endnotes)\.xml"
    r"|ppt/slides/slide\d+\.xml|ppt/notesSlides/notesSlide\d+\.xml"
    r"|xl/sharedStrings\.xml|xl/worksheets/sheet\d+\.xml"
    r"|content\.xml|Index/Document\.iwa)$"
)


def office(data: bytes) -> str:
    """Word, PowerPoint, Excel and OpenDocument files are zips of XML: their text, in order."""
    try:
        archive = zipfile.ZipFile(io.BytesIO(data))
    except zipfile.BadZipFile as exc:
        raise Unreadable("the document is damaged") from exc
    names = archive.namelist()
    if "QuickLook/Preview.pdf" in names:  # Pages, Numbers, Keynote: their preview has the text
        return pdf(archive.read("QuickLook/Preview.pdf"))

    def order(name: str) -> tuple[str, int]:
        number = re.search(r"(\d+)\.xml$", name)
        return (re.sub(r"\d+\.xml$", "", name), int(number.group(1)) if number else 0)

    parts: list[str] = []
    for name in sorted((n for n in names if _OFFICE_PARTS.match(n) and n.endswith(".xml")), key=order):
        xml = archive.read(name).decode("utf-8", errors="replace")
        if name.startswith("xl/worksheets/"):
            # Numbers are in the sheets; words are in sharedStrings. Only inline strings here.
            xml = " ".join(re.findall(r"<is>.*?</is>", xml, flags=re.DOTALL))
        xml = _PARAGRAPH_ENDS.sub("\n", xml)
        text = html.unescape(_XML_TAGS.sub(" " if name.startswith("xl/") else "", xml))
        if text.strip():
            parts.append(text)
    if not parts:
        raise Unreadable("no text in the document")
    return "\n\n".join(parts)


def _legacy_office(data: bytes) -> str:
    """An old .doc/.xls/.ppt: the runs of readable text in it, which is most of the words."""
    runs = re.findall(rb"(?:[\x20-\x7e]\x00){4,}", data)
    text = "\n".join(r.decode("utf-16-le", errors="ignore") for r in runs)
    if len(text) < 20:
        runs = re.findall(rb"[\x20-\x7e\n]{6,}", data)
        text = "\n".join(r.decode("latin-1") for r in runs)
    if not text.strip():
        raise Unreadable("no text in the document")
    return text


def rtf(text: str) -> str:
    text = re.sub(r"\\par[d]?\b", "\n", text)
    text = re.sub(r"\\'([0-9a-fA-F]{2})", lambda m: bytes.fromhex(m.group(1)).decode("latin-1"), text)
    text = re.sub(r"\\[a-zA-Z]+-?\d* ?|[{}]", "", text)
    return text


def strip_html(text: str) -> str:
    text = re.sub(r"(?is)<(script|style)\b.*?</\1>", " ", text)
    text = re.sub(r"(?i)<br\s*/?>|</(p|div|li|tr|h\d)>", "\n", text)
    return html.unescape(_XML_TAGS.sub(" ", text))
