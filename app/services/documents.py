"""Turn a file into structured parts: page, section heading, kind, text.

Parsers only read. Office files are checked for decompression bombs first, and text
inside a document is data everywhere downstream.
"""
from __future__ import annotations

import csv
import hashlib
import io
import re
import shutil
import subprocess
import tempfile
import zipfile
from dataclasses import dataclass
from html.parser import HTMLParser
from pathlib import Path

CODE_SUFFIXES = {".m", ".py", ".c", ".h", ".cpp", ".hpp", ".v", ".sv", ".vhd"}
IMAGE_SUFFIXES = {".png", ".jpg", ".jpeg", ".tif", ".tiff", ".bmp"}
TEXT_SUFFIXES = {".txt", ".md", ".markdown", ".tex", ".vtt", ".srt"}
SUPPORTED_SUFFIXES = (
    {".pdf", ".docx", ".pptx", ".xlsx", ".csv", ".html", ".htm"} | TEXT_SUFFIXES | CODE_SUFFIXES | IMAGE_SUFFIXES
)
MAX_UNZIPPED = 600 * 1024 * 1024


@dataclass
class Part:
    page: int | None
    text: str
    section: str | None = None
    kind: str = "text"  # text | table | ocr | code


@dataclass
class Extraction:
    parts: list[Part]
    notes: list[str]


def sha256_bytes(data: bytes) -> str:
    return hashlib.sha256(data).hexdigest()


def _check_zip(data: bytes) -> None:
    try:
        with zipfile.ZipFile(io.BytesIO(data)) as z:
            if sum(i.file_size for i in z.infolist()) > MAX_UNZIPPED:
                raise ValueError("this file expands to an unsafe size and was not opened")
    except zipfile.BadZipFile as exc:
        raise ValueError("the file is damaged or is not a real Office document") from exc


def tesseract_path() -> str | None:
    found = shutil.which("tesseract")
    if found:
        return found
    default = Path(r"C:\Program Files\Tesseract-OCR\tesseract.exe")
    return str(default) if default.exists() else None


def ocr_png(png: bytes) -> str:
    exe = tesseract_path()
    if not exe:
        raise RuntimeError("OCR needs Tesseract, which is not installed")
    with tempfile.TemporaryDirectory() as tmp:
        path = Path(tmp) / "page.png"
        path.write_bytes(png)
        r = subprocess.run([exe, str(path), "stdout", "-l", "eng", "--psm", "3"], capture_output=True, timeout=120, check=False)
    if r.returncode:
        raise RuntimeError("Tesseract could not read the page")
    return r.stdout.decode("utf-8", "replace").strip()


def _pdf(data: bytes, ocr_max_pages: int) -> Extraction:
    from pypdf import PdfReader
    from pypdf.errors import PdfReadError

    notes: list[str] = []
    try:
        reader = PdfReader(io.BytesIO(data))
        if reader.is_encrypted and not reader.decrypt(""):
            raise ValueError("the PDF is password protected")
        texts = []
        for i, page in enumerate(reader.pages):
            try:
                texts.append(page.extract_text() or "")
            except Exception as exc:  # one broken page must not lose the rest
                texts.append("")
                notes.append(f"page {i + 1} could not be read ({type(exc).__name__})")
    except PdfReadError as exc:
        raise ValueError(f"the PDF is damaged: {exc}") from exc
    parts = [Part(i + 1, t) for i, t in enumerate(texts)]
    scanned = [i for i, t in enumerate(texts) if len(re.sub(r"\W", "", t)) < 25]
    if scanned and not tesseract_path():
        notes.append(f"{len(scanned)} page(s) have little or no text and look scanned; install Tesseract to read them")
    elif scanned:
        import pypdfium2 as pdfium

        pdf = pdfium.PdfDocument(data)
        read = 0
        try:
            for i in scanned[:ocr_max_pages]:
                buf = io.BytesIO()
                pdf[i].render(scale=2.5).to_pil().save(buf, "PNG")
                text = ocr_png(buf.getvalue())
                if len(text) > len(texts[i]):
                    parts[i] = Part(i + 1, text, kind="ocr")
                    read += 1
        finally:
            pdf.close()
        if read:
            notes.append(f"{read} scanned page(s) read with OCR; check equations against the original")
        if len(scanned) > ocr_max_pages:
            notes.append(f"OCR stopped after {ocr_max_pages} pages")
    return Extraction(parts, notes)


def _table_text(rows: list[list[str]]) -> str:
    return "\n".join(" | ".join(re.sub(r"\s+", " ", c).strip() for c in r) for r in rows if any(c.strip() for c in r))


def _docx(data: bytes) -> Extraction:
    from docx import Document
    from docx.table import Table

    parts, section, buf = [], None, []

    def flush():
        if buf:
            parts.append(Part(None, "\n".join(buf), section))
            buf.clear()

    equations = 0
    for block in Document(io.BytesIO(data)).iter_inner_content():
        if isinstance(block, Table):
            flush()
            parts.append(Part(None, _table_text([[c.text for c in r.cells] for r in block.rows]), section, "table"))
            continue
        # Word equations live outside run text; keep their characters rather than dropping them.
        maths = "".join(t.text or "" for t in block._p.iter("{http://schemas.openxmlformats.org/officeDocument/2006/math}t"))
        equations += bool(maths)
        text = (block.text + (f" {maths}" if maths else "")).strip()
        if not text:
            continue
        if (block.style.name or "").lower().startswith(("heading", "title")):
            flush()
            section = text[:300]
        buf.append(text)
    flush()
    return Extraction(parts, [f"{equations} equation(s) kept as plain characters"] if equations else [])


def _pptx(data: bytes) -> Extraction:
    from pptx import Presentation

    parts = []

    def walk(shapes):
        for sh in shapes:
            if sh.shape_type == 6:  # group
                yield from walk(sh.shapes)
            else:
                yield sh

    for n, slide in enumerate(Presentation(io.BytesIO(data)).slides, start=1):
        title = slide.shapes.title.text.strip()[:300] if slide.shapes.title is not None and slide.shapes.title.text else None
        texts = []
        for sh in walk(slide.shapes):
            if getattr(sh, "has_table", False) and sh.has_table:
                parts.append(Part(n, _table_text([[c.text for c in r.cells] for r in sh.table.rows]), title, "table"))
            elif getattr(sh, "has_text_frame", False) and sh.text_frame.text.strip():
                texts.append(sh.text_frame.text)
        if slide.has_notes_slide and slide.notes_slide.notes_text_frame and slide.notes_slide.notes_text_frame.text.strip():
            texts.append("Speaker notes: " + slide.notes_slide.notes_text_frame.text)
        parts.append(Part(n, "\n".join(texts), title))
    return Extraction(parts, [])


class _HTML(HTMLParser):
    def __init__(self):
        super().__init__()
        self.skip, self.out, self.section, self.heading, self.parts = 0, [], None, None, []

    def handle_starttag(self, tag, attrs):
        if tag in {"script", "style", "noscript", "template"}:
            self.skip += 1
        if tag in {"h1", "h2", "h3", "h4"}:
            self.flush()
            self.heading = []
        if tag in {"p", "li", "br", "tr", "div"}:
            self.out.append("\n")

    def handle_endtag(self, tag):
        if tag in {"script", "style", "noscript", "template"}:
            self.skip = max(0, self.skip - 1)
        if tag in {"h1", "h2", "h3", "h4"} and self.heading is not None:
            self.section = "".join(self.heading).strip()[:300] or None
            self.heading = None

    def handle_data(self, data):
        if not self.skip:
            self.out.append(data)
            if self.heading is not None:
                self.heading.append(data)

    def flush(self):
        text = "".join(self.out).strip()
        if text:
            self.parts.append(Part(None, text, self.section))
        self.out = []


def extract(filename: str, data: bytes, ocr_max_pages: int = 60) -> Extraction:
    suffix = Path(filename).suffix.lower()
    if suffix == ".pdf":
        return _pdf(data, ocr_max_pages)
    if suffix in {".docx", ".pptx", ".xlsx"}:
        _check_zip(data)
    if suffix == ".docx":
        return _docx(data)
    if suffix == ".pptx":
        return _pptx(data)
    if suffix == ".xlsx":
        from openpyxl import load_workbook

        wb = load_workbook(io.BytesIO(data), read_only=True, data_only=True)
        parts = []
        for n, ws in enumerate(wb.worksheets, start=1):
            rows = [["" if c is None else str(c) for c in r[:40]] for r in ws.iter_rows(max_row=3000, values_only=True)]
            parts.append(Part(n, _table_text(rows), ws.title, "table"))
        return Extraction(parts, [])
    if suffix in IMAGE_SUFFIXES:
        from PIL import Image

        try:
            buf = io.BytesIO()
            Image.open(io.BytesIO(data)).convert("RGB").save(buf, "PNG")
            return Extraction([Part(1, ocr_png(buf.getvalue()), kind="ocr")], ["read with OCR; check it against the image"])
        except RuntimeError as exc:
            raise ValueError(str(exc)) from exc
        except (OSError, Image.DecompressionBombError) as exc:
            raise ValueError("the image could not be opened") from exc
    if suffix in TEXT_SUFFIXES | CODE_SUFFIXES | {".csv", ".html", ".htm"}:
        notes = []
        try:
            text = data.decode("utf-8-sig")
        except UnicodeDecodeError:
            text = data.decode("cp1252", "replace")
            notes.append("not UTF-8; read as Windows text")
        if suffix == ".csv":
            rows = list(csv.reader(io.StringIO(text)))[:5000]
            return Extraction([Part(None, _table_text(rows), kind="table")], notes)
        if suffix in {".html", ".htm"}:
            parser = _HTML()
            parser.feed(text)
            parser.flush()
            return Extraction(parser.parts, notes)
        if suffix in CODE_SUFFIXES:
            return Extraction([Part(None, text, kind="code")], notes)
        if suffix in {".md", ".markdown"}:
            parts, section, buf = [], None, []
            for line in text.splitlines():
                m = re.match(r"#{1,4}\s+(.+)", line)
                if m:
                    if any(x.strip() for x in buf):
                        parts.append(Part(None, "\n".join(buf), section))
                    section, buf = m.group(1).strip()[:300], []
                buf.append(line)
            parts.append(Part(None, "\n".join(buf), section))
            return Extraction(parts, notes)
        return Extraction([Part(None, text)], notes)
    raise ValueError(f"{suffix or 'files without an extension'} is not a supported format")


def extract_pages(filename: str, data: bytes) -> list[tuple[int | None, str]]:
    return [(p.page, p.text) for p in extract(filename, data).parts]


def chunk_pages(pages, target_chars: int = 1800, overlap_chars: int = 250) -> list[tuple[int | None, str]]:
    chunks: list[tuple[int | None, str]] = []
    for page, raw_text in pages:
        clean = raw_text.replace("\r\n", "\n").replace("\r", "\n")
        clean = re.sub(r"[ \t]+", " ", clean)
        clean = re.sub(r"\n{3,}", "\n\n", clean).strip()
        if not clean:
            continue
        start = 0
        while start < len(clean):
            end = min(len(clean), start + target_chars)
            if end < len(clean):
                split = max(clean.rfind("\n", start + target_chars // 2, end), clean.rfind(". ", start + target_chars // 2, end))
                if split > start:
                    end = split + 1
            content = clean[start:end].strip()
            if content:
                chunks.append((page, content))
            if end >= len(clean):
                break
            start = max(start + 1, end - overlap_chars)
    return chunks


def chunk_parts(parts: list[Part], target_chars: int = 1100, overlap_chars: int = 150) -> list[Part]:
    """Chunks never cross a page or a section, so a citation always points at one place."""
    return [Part(p.page, text, p.section, p.kind) for p in parts
            for _, text in chunk_pages([(p.page, p.text)], target_chars, 0 if p.kind in {"table", "code"} else overlap_chars)]


_TYPE_RULES = [
    (("marking", "rubric", "mark scheme", "markscheme"), "marking_criteria"),
    (("coursework", "assignment", "assessment brief", "cw1", "cw2", "brief"), "coursework_spec"),
    (("handbook", "module guide"), "handbook"),
    (("syllabus", "module specification", "module spec"), "syllabus"),
    (("past paper", "exam paper", "past exam", "examination"), "past_paper"),
    (("worked example", "solution"), "worked_examples"),
    (("transcript",), "transcript"),
    (("lecture", "slides"), "lecture"),
    (("tutorial", "problem sheet", "problem set", "example sheet"), "tutorial"),
    (("lab ", "laboratory", "lab_", "labsheet"), "lab"),
    (("revision",), "revision"),
    (("notes",), "notes"),
]


def infer_document_type(filename: str) -> str:
    name = re.sub(r"[_\-]+", " ", Path(filename).stem.casefold()) + " "
    if Path(filename).suffix.lower() in CODE_SUFFIXES:
        return "code"
    return next((value for needles, value in _TYPE_RULES if any(n in name for n in needles)), "other")


def infer_week(path_or_name: str) -> str | None:
    m = re.search(r"\b(?:week|wk|lecture|lec)[ _\-]*0*(\d{1,2})\b", path_or_name.replace("_", " "), re.I)
    return f"Week {m.group(1)}" if m and re.search(r"week|wk", m.group(0), re.I) else None
