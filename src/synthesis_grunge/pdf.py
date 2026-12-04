"""Extract PDF text page by page and split it into chunks with page markers."""

from __future__ import annotations

import json

import hashlib
import re
import unicodedata
from dataclasses import dataclass, field
from pathlib import Path

from pypdf import PdfReader


@dataclass
class PdfDocument:
    id: str
    path: Path
    sha256: str
    pages: list[str] = field(default_factory=list)

    @property
    def has_text(self) -> bool:
        return sum(len(p.strip()) for p in self.pages) > 200


def sha256_of(path: Path) -> str:
    h = hashlib.sha256()
    with path.open("rb") as f:
        for block in iter(lambda: f.read(1 << 16), b""):
            h.update(block)
    return h.hexdigest()


def extract_pages(path: Path) -> list[str]:
    reader = PdfReader(str(path))
    pages = []
    for page in reader.pages:
        try:
            pages.append(page.extract_text() or "")
        except Exception:  # broken page: leave empty, process the rest
            pages.append("")
    return pages


ID_FILE = "pdf_ids.json"  # in <project>/.cache/: file name -> S number, so that numbers never shift


def stable_ids(pdf_dir: Path, files: list[Path]) -> dict[str, str]:
    """S numbers per file name that stay the same when PDFs are added or removed. The ids are part of
    the prompts, and the cache key contains the prompt: shifting numbers would make every later PDF a new
    question for the models (new answers, possibly new decisions). The first call numbers the files in
    sort order, as before; later files get the next free number. Stored in <project>/.cache/pdf_ids.json
    (next to the answers that depend on the numbers)."""
    path = pdf_dir.parent / ".cache" / ID_FILE
    try:
        known = json.loads(path.read_text(encoding="utf-8")) if path.is_file() else {}
    except (OSError, ValueError):
        known = {}
    used = [int(v[1:]) for v in known.values() if isinstance(v, str) and v[1:].isdigit()]
    nxt = max(used, default=0) + 1
    changed = False
    for f in files:
        if f.name not in known:
            known[f.name] = f"S{nxt:02d}"
            nxt += 1
            changed = True
    if changed:
        try:
            path.parent.mkdir(exist_ok=True)
            path.write_text(json.dumps(known, ensure_ascii=False, indent=1, sort_keys=True), encoding="utf-8")
        except OSError:
            pass
    return known


def load_pdfs(pdf_dir: Path, only: list[str] | None = None) -> list[PdfDocument]:
    """IDs (S01, S02 ...) are stable per file name (pdf_ids.json, see stable_ids); with `only` only those
    files are read, with the same ids."""
    files = sorted(p for p in pdf_dir.iterdir() if p.suffix.lower() == ".pdf")
    ids = stable_ids(pdf_dir, files)
    keep = set(only) if only is not None else None
    docs = []
    for path in files:
        if keep is not None and path.name not in keep:
            continue
        docs.append(PdfDocument(id=ids[path.name], path=path, sha256=sha256_of(path), pages=extract_pages(path)))
    return docs


def with_page_markers(pages: list[str], start: int = 1) -> str:
    return "\n\n".join(f"[[PAGE {n}]]\n{text.strip()}" for n, text in enumerate(pages, start=start))


def chunk_pages(pages: list[str], max_chars: int) -> list[str]:
    """Splits the document at page boundaries into chunks <= max_chars (page markers are kept)."""
    chunks: list[str] = []
    current: list[str] = []
    size = 0
    for n, text in enumerate(pages, start=1):
        block = f"[[PAGE {n}]]\n{text.strip()}"
        if current and size + len(block) > max_chars:
            chunks.append("\n\n".join(current))
            current, size = [], 0
        # cut an overlong single page
        current.append(block[:max_chars])
        size += len(block) + 2
    if current:
        chunks.append("\n\n".join(current))
    return chunks


def head_and_tail(pages: list[str], head: int = 3, max_chars: int = 15000) -> str:
    """Opening pages for bibliographic data and overview."""
    return with_page_markers(pages[:head])[:max_chars]


_WS = re.compile(r"\s+")


def normalize(text: str) -> str:
    text = unicodedata.normalize("NFKC", text)
    text = text.replace("­", "")  # soft hyphen
    text = re.sub(r"-\s*\n\s*", "", text)  # hyphenation at line end
    text = text.replace("“", '"').replace("”", '"').replace("„", '"')
    text = text.replace("‘", "'").replace("’", "'")
    return _WS.sub(" ", text).strip().lower()
