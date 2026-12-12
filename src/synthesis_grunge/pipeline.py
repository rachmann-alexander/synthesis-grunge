"""Steps of the synthesis matrix method:

1. Read the sources (PDF -> text, bibliographic data, short summary)
2. Determine and describe the themes                          -> rows
3. Fill the matrix: notes and verbatim quotes per source and theme -> cells
4. Check the quotes against the PDF text
5. Create a "conversation" between the sources per theme
"""

from __future__ import annotations

import logging
import re
from concurrent.futures import ThreadPoolExecutor
from dataclasses import dataclass, field
from typing import Mapping, Union
from datetime import datetime, timezone
from pathlib import Path

from . import __version__, prompts
from .llm import LLM, FallbackLLM, LLMError, complete_json
from .config import Config

PIPELINE_ROLES = ("describe", "themes", "cells", "conversation", "review", "revise")
OPTIONAL_ROLES = {"review": "cells", "revise": "cells"}  # missing in a mapping: use this role instead
from .pdf import PdfDocument, chunk_pages, head_and_tail, load_pdfs, normalize
from .schema import SCHEMA_VERSION

log = logging.getLogger(__name__)


@dataclass
class Settings:
    themes: list[str] = field(default_factory=list)
    theme_descriptions: dict = field(default_factory=dict)  # label -> description given by the user
    research_question: str | None = None
    n_themes: int = 6
    language: str = "English"
    citation_style: str = "APA 7"
    max_chars: int = 120_000
    max_quotes: int = 3
    workers: int = 4
    conversation: bool = True
    review: bool = True

    @classmethod
    def from_config(cls, cfg: "Config") -> "Settings":
        return cls(
            themes=list(cfg.synthesis.themes),
            theme_descriptions=dict(cfg.theme_descriptions),
            research_question=cfg.synthesis.research_question or None,
            n_themes=cfg.synthesis.n_themes,
            language=cfg.synthesis.language,
            citation_style=cfg.synthesis.citation_style,
            max_chars=cfg.reading.max_chars,
            max_quotes=cfg.reading.max_quotes,
            workers=cfg.run.workers,
            conversation=cfg.reading.conversation,
            review=cfg.reading.review,
        )


Models = Union[LLM, Mapping[str, LLM]]


def _role_map(models: Models) -> dict[str, LLM]:
    if isinstance(models, Mapping):
        missing = [r for r in PIPELINE_ROLES if r not in models and r not in OPTIONAL_ROLES]
        if missing:
            raise ValueError(f"Models missing for roles: {', '.join(missing)}")
        return {r: models[r] if r in models else models[OPTIONAL_ROLES[r]] for r in PIPELINE_ROLES}
    return {r: models for r in PIPELINE_ROLES}


def _str_list(value) -> list[str]:
    if not isinstance(value, list):
        return []
    return [str(v).strip() for v in value if str(v).strip()]


def _opt_str(value) -> str | None:
    if value is None:
        return None
    s = str(value).strip()
    return s if s and s.lower() not in ("null", "none", "n/a") else None


# ---------------------------------------------------------------- step 1: sources

def describe_sources(llm: LLM, docs: list[PdfDocument], s: Settings, warnings: list[str],
                     bib_keys: dict[str, str] | None = None) -> list[dict]:
    def one(doc: PdfDocument) -> dict:
        base = {
            "id": doc.id,
            "file": doc.path.name,
            "sha256": doc.sha256,
            "page_count": len(doc.pages),
            "text_extracted": doc.has_text,
            "bibtex_key": (bib_keys or {}).get(doc.path.name),
        }
        if not doc.has_text:
            warnings.append(f"{doc.id} ({doc.path.name}): no extractable text (scan?). Run OCR first.")
            return {**base, "column_label": doc.path.stem, "authors": [], "year": None, "title": None,
                    "venue": None, "doi": None, "citation": doc.path.name, "summary": None, "key_concepts": []}
        meta = complete_json(llm, prompts.system(), prompts.describe_source(
            doc.id, doc.path.name, head_and_tail(doc.pages), s.citation_style, s.language))
        return {
            **base,
            "column_label": _opt_str(meta.get("column_label")) or doc.path.stem,
            "authors": _str_list(meta.get("authors")),
            "year": _opt_str(meta.get("year")),
            "title": _opt_str(meta.get("title")),
            "venue": _opt_str(meta.get("venue")),
            "doi": _opt_str(meta.get("doi")),
            "citation": _opt_str(meta.get("citation")) or doc.path.name,
            "summary": _opt_str(meta.get("summary")),
            "key_concepts": _str_list(meta.get("key_concepts")),
        }

    with ThreadPoolExecutor(max_workers=s.workers) as pool:
        sources = list(pool.map(one, docs))
    # make equal column labels distinguishable (e.g. two texts by Smith)
    seen: dict[str, int] = {}
    for src in sources:
        label = src["column_label"]
        if label in seen:
            seen[label] += 1
            src["column_label"] = f"{label} ({src['year'] or src['id']})"
        else:
            seen[label] = 1
    return sources


# ---------------------------------------------------------------- step 2: themes

def build_themes(llm: LLM, sources: list[dict], s: Settings) -> list[dict]:
    usable = [x for x in sources if x["text_extracted"]]
    data = complete_json(llm, prompts.system(), prompts.propose_themes(
        usable, s.themes, s.n_themes, s.research_question, s.language))
    raw = data.get("themes") or []
    themes = []
    if s.themes:
        # the researcher's themes win: order and labels stay, the LLM only adds descriptions
        by_label = {normalize(str(t.get("label", ""))): t for t in raw}
        for i, label in enumerate(s.themes, start=1):
            t = by_label.get(normalize(label)) or (raw[i - 1] if i - 1 < len(raw) else {})
            if s.theme_descriptions.get(label):  # the researcher's definition wins
                t = {**t, "description": s.theme_descriptions[label]}
            themes.append(_theme(i, label, t, "user"))
    else:
        for i, t in enumerate(raw, start=1):
            if _opt_str(t.get("label")):
                themes.append(_theme(i, str(t["label"]).strip(), t, "llm"))
    if not themes:
        raise RuntimeError("The LLM returned no themes.")
    return themes


def _theme(i: int, label: str, t: dict, origin: str) -> dict:
    return {
        "id": f"T{i}",
        "label": label,
        "description": _opt_str(t.get("description")) or label,
        "origin": origin,
    }


# ---------------------------------------------------------------- step 3: cells

def fill_column(llm: LLM, doc: PdfDocument, source: dict, themes: list[dict], s: Settings) -> dict[str, dict | None]:
    if not doc.has_text:
        return {t["id"]: None for t in themes}
    chunks = chunk_pages(doc.pages, s.max_chars)
    notes: dict[str, list[str]] = {t["id"]: [] for t in themes}
    quotes: dict[str, list[dict]] = {t["id"]: [] for t in themes}
    for n, chunk in enumerate(chunks, start=1):
        data = complete_json(llm, prompts.system(), prompts.fill_cells(
            doc.id, source["column_label"], themes, chunk, n, len(chunks), s.language, s.max_quotes))
        for cell in data.get("cells") or []:
            tid = str(cell.get("theme_id", "")).strip()
            if tid not in notes or not cell.get("addressed"):
                continue
            note = _opt_str(cell.get("notes"))
            if note:
                notes[tid].append(note)
            for q in cell.get("quotes") or []:
                text = _opt_str(q.get("text") if isinstance(q, dict) else q)
                if text:
                    quotes[tid].append({"text": text, "page": _page(q.get("page") if isinstance(q, dict) else None)})

    column: dict[str, dict | None] = {}
    for t in themes:
        tid = t["id"]
        if not notes[tid] and not quotes[tid]:
            column[tid] = None
            continue
        if len(notes[tid]) > 1:
            merged = complete_json(llm, prompts.system(), prompts.merge_notes(
                t["label"], source["column_label"], notes[tid], s.language))
            note = _opt_str(merged.get("notes")) or " ".join(notes[tid])
        else:
            note = notes[tid][0] if notes[tid] else ""
        column[tid] = {"notes": note, "quotes": verify_quotes(doc, _dedupe(quotes[tid]))}
    return column


def _page(value) -> int | None:
    try:
        return int(value)
    except (TypeError, ValueError):
        return None


def _dedupe(quotes: list[dict]) -> list[dict]:
    seen, out = set(), []
    for q in quotes:
        key = normalize(q["text"])
        if key not in seen:
            seen.add(key)
            out.append(q)
    return out


# ---------------------------------------------------------------- step 4: quote check

_OMISSION = re.compile(r"\[[^\]]{0,40}\]|\.\s?\.\s?\.|…")
_NOT_ALNUM = re.compile(r"[\W_]+")
MIN_PART = 12  # characters (letters and digits) a part between omissions needs to count


def _alnum(text: str) -> str:
    """Letters and digits only: ignores punctuation, quote marks, dashes and spaces (PDF extraction loses or
    adds them)."""
    return _NOT_ALNUM.sub("", text)


def verify_quotes(doc: PdfDocument, quotes: list[dict]) -> list[dict]:
    """Checks each quote against the PDF text. match says how it was found:
    "exact"       verbatim (after normalising case, quote marks and hyphenation),
    "punctuation" only punctuation, quote marks, dashes or spaces differ,
    "omission"    the quote leaves something out ("...", "[...]") and every part is in the text, in order.
    If the quote is on another page than stated, the page is corrected."""
    pages = [normalize(p) for p in doc.pages]
    loose_pages = [_alnum(p) for p in pages]
    starts, pos = [], 0  # where each page starts in the joined loose text
    for lp in loose_pages:
        starts.append(pos)
        pos += len(lp)
    loose_all = "".join(loose_pages)

    def page_at(offset: int) -> int:
        n = 1
        for i, st in enumerate(starts, start=1):
            if st <= offset:
                n = i
        return n

    out = []
    for q in quotes:
        needle = normalize(q["text"]).strip(" .\"'…")
        page = q.get("page")
        match = None
        if needle:
            if page and 1 <= page <= len(pages) and needle in pages[page - 1]:
                match = "exact"
            else:
                for i, text in enumerate(pages, start=1):
                    if needle in text:
                        page, match = i, "exact"
                        break
                else:
                    if needle in " ".join(pages):  # across page boundaries
                        match = "exact"
            if match is None:
                loose = _alnum(needle)
                at = loose_all.find(loose) if len(loose) >= MIN_PART else -1
                if at >= 0:
                    page, match = page_at(at), "punctuation"
            if match is None and _OMISSION.search(needle):
                # parts too short to be telling ("and", "the") are skipped
                parts = [x for x in (_alnum(y) for y in _OMISSION.split(needle)) if len(x) >= MIN_PART]
                if parts and sum(map(len, parts)) >= 2 * MIN_PART:
                    at, first = 0, None
                    for part in parts:
                        found = loose_all.find(part, at)
                        if found < 0:
                            first = None
                            break
                        first = found if first is None else first
                        at = found + len(part)
                    if first is not None:
                        page, match = page_at(first), "omission"
        entry = {"text": q["text"], "page": page, "verified": match is not None}
        if match:
            entry["match"] = match
        out.append(entry)
    return out


# ---------------------------------------------------------------- step 5: conversation

def build_conversation(llm: LLM, theme: dict, cells: dict[str, dict | None], sources: list[dict], s: Settings) -> dict | None:
    labels = {x["id"]: x["column_label"] for x in sources}
    material = [
        {"source_id": sid, "column_label": labels[sid], "notes": c["notes"],
         "quotes": [q["text"] for q in c["quotes"] if q["verified"]]}
        for sid, c in cells.items() if c
    ]
    if not material:
        return None
    data = complete_json(llm, prompts.system(), prompts.conversation(theme, material, s.language))
    valid = set(labels)

    def points(key: str) -> list[dict]:
        out = []
        for p in data.get(key) or []:
            if isinstance(p, dict) and _opt_str(p.get("point")):
                out.append({"point": str(p["point"]).strip(),
                            "source_ids": [i for i in _str_list(p.get("source_ids")) if i in valid]})
        return out

    return {
        "synthesis": _opt_str(data.get("synthesis")) or "",
        "agreements": points("agreements"),
        "disagreements": points("disagreements"),
        "gaps": _str_list(data.get("gaps")),
    }


# ---------------------------------------------------------------- step 6: review

def _sentences_citing(text: str, sid: str) -> list[str]:
    return [x.strip() for x in re.split(r"(?<=[.!?])\s+", text or "") if re.search(rf"\b{sid}\b", x)]


def matrix_about(source: dict, themes: list[dict], matrix: list[dict]) -> list[dict]:
    """What the matrix says about one source: its cells and the statements of the syntheses citing it."""
    sid = source["id"]
    out = []
    for t, row in zip(themes, matrix):
        cell = row["cells"].get(sid)
        conv = row.get("conversation") or {}
        cited = _sentences_citing(conv.get("synthesis", ""), sid)
        cited += [f"Agreement: {p['point']}" for p in conv.get("agreements") or [] if sid in p.get("source_ids", [])]
        cited += [f"Disagreement: {p['point']}" for p in conv.get("disagreements") or [] if sid in p.get("source_ids", [])]
        out.append({"theme_id": t["id"],
                    "cell": {"notes": cell["notes"], "quotes": [q["text"] for q in cell["quotes"]]} if cell else None,
                    "statements_in_synthesis": cited})
    return out


FINDING_TYPES = {"unsupported", "inaccurate", "missing", "misattributed", "quote"}


def review_source(llm: LLM, doc: PdfDocument, source: dict, themes: list[dict], matrix: list[dict],
                  s: Settings) -> dict:
    """Findings of the reviewer for one source; evidence quotes checked against the PDF text."""
    if not doc.has_text:
        return {"findings": [], "assessment": None}
    about = matrix_about(source, themes, matrix)
    valid = {t["id"] for t in themes}
    chunks = chunk_pages(doc.pages, s.max_chars)
    findings, assessments, failed_parts = [], [], []
    for n, chunk in enumerate(chunks, start=1):
        try:
            data = complete_json(llm, prompts.system(), prompts.review(
                doc.id, source["column_label"], themes, about, chunk, n, len(chunks), s.language))
        except (LLMError, ValueError) as e:
            if len(chunks) == 1:
                raise
            failed_parts.append(f"part {n} of {len(chunks)}: {str(e)[:120]}")
            continue
        if _opt_str(data.get("assessment")):
            assessments.append(str(data["assessment"]).strip())
        for f in data.get("findings") or []:
            if not isinstance(f, dict) or str(f.get("theme_id", "")).strip() not in valid or not _opt_str(f.get("comment")):
                continue
            ev = f.get("evidence") if isinstance(f.get("evidence"), dict) else None
            evidence = None
            if ev and _opt_str(ev.get("text")):
                evidence = verify_quotes(doc, [{"text": str(ev["text"]).strip(), "page": _page(ev.get("page"))}])[0]
            ftype = str(f.get("type") or "").strip().lower()
            findings.append({
                "source_id": source["id"], "theme_id": str(f["theme_id"]).strip(),
                "target": "synthesis" if str(f.get("target", "")).strip().lower() == "synthesis" else "cell",
                "type": ftype if ftype in FINDING_TYPES else "other",
                "comment": str(f["comment"]).strip(), "suggestion": _opt_str(f.get("suggestion")) or "",
                "evidence": evidence,
            })
    if failed_parts and len(failed_parts) == len(chunks):
        raise LLMError("every part failed; " + failed_parts[0])
    out = {"findings": findings, "assessment": " ".join(assessments) or None}
    if failed_parts:
        out["failed_parts"] = failed_parts
    return out


# ---------------------------------------------------------------- step 7: revision

REVISE_BATCH = 15  # findings per revision call; long answers get cut off at the model's output limit


def revise_row(llm: LLM, theme: dict, row: dict, findings: list[dict], docs: dict[str, PdfDocument],
               sources: list[dict], s: Settings) -> dict:
    """Works the findings for one theme into its row, in batches of REVISE_BATCH findings; each batch sees the
    row as the batches before left it. Changes row in place; returns the revision record. A failing batch
    is reported (its findings get "no answer"); the row fails only if every batch fails."""
    batches = [findings[i:i + REVISE_BATCH] for i in range(0, len(findings), REVISE_BATCH)]
    record = {"theme_id": theme["id"], "changed_cells": {}, "conversation_changed": False,
              "conversation_before": None, "quotes_rejected": 0}
    errors = []
    for n, batch in enumerate(batches, start=1):
        try:
            part = _revise_batch(llm, theme, row, batch, docs, sources, s, batched=len(batches) > 1)
        except (LLMError, ValueError) as e:
            errors.append(f"batch {n}/{len(batches)}: {str(e)[:160]}")
            for f in batch:
                f["response"] = {"action": "no answer", "note": "revision failed"}
            continue
        for sid, ch in part["changed_cells"].items():
            if sid in record["changed_cells"]:  # keep the state before the first change
                ch = {**ch, "before": record["changed_cells"][sid]["before"],
                      "quotes_removed": ch["quotes_removed"] + record["changed_cells"][sid]["quotes_removed"]}
            record["changed_cells"][sid] = ch
        if part["conversation_changed"]:
            record["conversation_before"] = record["conversation_before"] or part["conversation_before"]
            record["conversation_changed"] = True
        record["quotes_rejected"] += part["quotes_rejected"]
    if errors and len(errors) == len(batches):
        raise LLMError("; ".join(errors))
    if errors:
        record["failed_batches"] = errors
    record["batches"] = len(batches)
    return record


def _revise_batch(llm: LLM, theme: dict, row: dict, findings: list[dict], docs: dict[str, PdfDocument],
                  sources: list[dict], s: Settings, batched: bool = False) -> dict:
    """One revision call. batched: only the cells of the sources the findings concern are sent."""
    labels = {x["id"]: x["column_label"] for x in sources}
    concerned = {f["source_id"] for f in findings}
    cells = [{"source_id": sid, "column_label": labels[sid], "notes": c["notes"],
              "quotes": [{"no": i, "text": q["text"], "page": q["page"], "verified": q["verified"]}
                         for i, q in enumerate(c["quotes"])]}
             for sid, c in row["cells"].items() if c and (not batched or sid in concerned)]
    numbered = [{"finding": i, "source_id": f["source_id"], "column_label": labels.get(f["source_id"], ""),
                 "target": f["target"], "type": f["type"], "comment": f["comment"], "suggestion": f["suggestion"],
                 "evidence": ({"text": f["evidence"]["text"], "page": f["evidence"]["page"]}
                              if f.get("evidence") and f["evidence"]["verified"] else None)}
                for i, f in enumerate(findings, start=1)]
    data = complete_json(llm, prompts.system(), prompts.revise(theme, cells, row.get("conversation"), numbered,
                                                               s.language))
    changed: dict[str, dict] = {}
    dropped_quotes = 0
    for sid, change in (data.get("cells") or {}).items():
        if sid not in row["cells"] or not isinstance(change, dict):
            continue
        old = row["cells"][sid]
        quotes = list(old["quotes"]) if old else []
        remove = {i for i in change.get("remove_quotes") or [] if isinstance(i, int)}
        quotes = [q for i, q in enumerate(quotes) if i not in remove]
        for q in change.get("add_quotes") or []:
            text = _opt_str(q.get("text") if isinstance(q, dict) else q)
            if not text or sid not in docs:
                continue
            checked = verify_quotes(docs[sid], [{"text": text, "page": _page(q.get("page") if isinstance(q, dict) else None)}])[0]
            if checked["verified"]:
                quotes.append(checked)
            else:
                dropped_quotes += 1  # the revision may only add quotes that are in the PDF
        notes = _opt_str(change.get("notes")) or (old["notes"] if old else "")
        if not notes and not quotes:
            continue
        new = {"notes": notes, "quotes": _dedupe_verified(quotes)}
        if new != old:
            changed[sid] = {"before": old["notes"] if old else None, "after": notes,
                            "quotes_removed": len(remove & set(range(len(old["quotes"])))) if old else 0}
            row["cells"][sid] = new

    conv_before = row.get("conversation")
    conv = data.get("conversation")
    conversation_changed = False
    if isinstance(conv, dict) and _opt_str(conv.get("synthesis")) and conv_before is not None:
        valid = set(labels)

        def points(key: str) -> list[dict]:
            return [{"point": str(p["point"]).strip(), "source_ids": [i for i in _str_list(p.get("source_ids")) if i in valid]}
                    for p in conv.get(key) or [] if isinstance(p, dict) and _opt_str(p.get("point"))]

        new_conv = {"synthesis": str(conv["synthesis"]).strip(), "agreements": points("agreements"),
                    "disagreements": points("disagreements"), "gaps": _str_list(conv.get("gaps"))}
        if new_conv != conv_before:
            row["conversation"] = new_conv
            conversation_changed = True

    responses = {}
    for r in data.get("responses") or []:
        if isinstance(r, dict) and isinstance(r.get("finding"), int) and 1 <= r["finding"] <= len(findings):
            action = str(r.get("action") or "").strip().lower()
            responses[r["finding"]] = {"action": action if action in ("accepted", "rejected") else "unclear",
                                       "note": _opt_str(r.get("note")) or ""}
    for i, f in enumerate(findings, start=1):
        f["response"] = responses.get(i, {"action": "no answer", "note": ""})
    return {"theme_id": theme["id"], "changed_cells": changed,
            "conversation_changed": conversation_changed,
            "conversation_before": conv_before["synthesis"] if conversation_changed and conv_before else None,
            "quotes_rejected": dropped_quotes}


def _dedupe_verified(quotes: list[dict]) -> list[dict]:
    seen, out = set(), []
    for q in quotes:
        key = normalize(q["text"])
        if key not in seen:
            seen.add(key)
            out.append(q)
    return out


def review_and_revise(m: dict[str, LLM], docs: list[PdfDocument], sources: list[dict], themes: list[dict],
                      matrix: list[dict], s: Settings, warnings: list[str] | None = None) -> dict:
    """A failing review of one source or revision of one theme is reported, not fatal."""
    warnings = warnings if warnings is not None else []
    log.info("Step 5/6: review of the matrix against the full texts (%d sources)", len(docs))
    done = [0]

    def one(pair):
        try:
            r = review_source(m["review"], pair[0], pair[1], themes, matrix, s)
        except (LLMError, ValueError) as e:
            log.warning("  %s: review failed (%s)", pair[0].id, str(e)[:200])
            warnings.append(f"Review of {pair[0].id} ({pair[0].path.name}) failed: {str(e)[:160]}")
            r = {"findings": [], "assessment": None, "failed": True}
        for err in r.get("failed_parts", []):
            log.warning("  %s: review of %s failed", pair[0].id, err)
            warnings.append(f"Review of {pair[0].id} ({pair[0].path.name}), {err}; the other parts count")
        done[0] += 1
        log.info("  %s reviewed (%d/%d): %d findings", pair[0].id, done[0], len(docs), len(r["findings"]))
        return r

    with ThreadPoolExecutor(max_workers=s.workers) as pool:
        reviews = list(pool.map(one, zip(docs, sources)))
    findings = [f for r in reviews for f in r["findings"]]
    for i, f in enumerate(findings, start=1):
        f["id"] = f"R{i}"
    by_doc = {d.id: d for d in docs}
    revisions = []
    todo = [(t, row, [f for f in findings if f["theme_id"] == t["id"]]) for t, row in zip(themes, matrix)]
    todo = [x for x in todo if x[2]]
    log.info("Step 6/6: revision of %d themes with %d findings", len(todo), len(findings))

    def rev(x):
        try:
            r = revise_row(m["revise"], x[0], x[1], x[2], by_doc, sources, s)
            for err in r.get("failed_batches", []):
                log.warning("  %s: part of the revision failed (%s)", x[0]["id"], err)
                warnings.append(f"Revision of {x[0]['id']} ({x[0]['label']}), {err}; its findings stay unanswered")
            return r
        except (LLMError, ValueError) as e:
            log.warning("  %s: revision failed (%s)", x[0]["id"], str(e)[:200])
            warnings.append(f"Revision of {x[0]['id']} ({x[0]['label']}) failed; the row stays as it was: {str(e)[:160]}")
            for f in x[2]:
                f["response"] = {"action": "no answer", "note": "revision failed"}
            return {"theme_id": x[0]["id"], "changed_cells": {}, "conversation_changed": False,
                    "conversation_before": None, "quotes_rejected": 0, "failed": True}

    with ThreadPoolExecutor(max_workers=s.workers) as pool:
        revisions = list(pool.map(rev, todo))
    return {
        "review_model": m["review"].name,
        "revise_model": m["revise"].name,
        "assessments": {src["id"]: r["assessment"] for src, r in zip(sources, reviews) if r["assessment"]},
        "findings": findings,
        "revisions": revisions,
        "summary": {
            "reviews_failed": sum(1 for r in reviews if r.get("failed")),
            "revisions_failed": sum(1 for r in revisions if r.get("failed")),
            "findings": len(findings),
            "accepted": sum(1 for f in findings if f.get("response", {}).get("action") == "accepted"),
            "rejected": sum(1 for f in findings if f.get("response", {}).get("action") == "rejected"),
            "cells_changed": sum(len(r["changed_cells"]) for r in revisions),
            "syntheses_changed": sum(1 for r in revisions if r["conversation_changed"]),
            "evidence_verified": sum(1 for f in findings if f.get("evidence") and f["evidence"]["verified"]),
        },
    }


# ---------------------------------------------------------------- full run

def run(models: Models, pdf_dir: Path, s: Settings, files: list[str] | None = None,
        bib_keys: dict[str, str] | None = None) -> dict:
    """files: use only these PDFs (result of the screening); None = all.
    bib_keys: file name -> BibTeX key."""
    m = _role_map(models)
    docs = load_pdfs(pdf_dir, only=files)
    if not docs:
        raise RuntimeError(f"No (included) PDF files in {pdf_dir}")
    warnings: list[str] = []
    log.info("Step 1/6: describing %d sources", len(docs))
    sources = describe_sources(m["describe"], docs, s, warnings, bib_keys)

    log.info("Step 2/6: determining themes")
    themes = build_themes(m["themes"], sources, s)

    log.info("Step 3/6: filling the matrix (%d themes x %d sources)", len(themes), len(sources))
    done = [0]

    def column(pair):
        col = fill_column(m["cells"], pair[0], pair[1], themes, s)
        done[0] += 1
        log.info("  %s read (%d/%d): %s", pair[0].id, done[0], len(docs), pair[0].path.name)
        return col

    with ThreadPoolExecutor(max_workers=s.workers) as pool:
        columns = list(pool.map(column, zip(docs, sources)))

    matrix = []
    for t in themes:
        cells = {src["id"]: col[t["id"]] for src, col in zip(sources, columns)}
        matrix.append({"theme_id": t["id"], "cells": cells, "conversation": None})

    if s.conversation:
        log.info("Step 4/6: conversation between the sources per theme")
        with ThreadPoolExecutor(max_workers=s.workers) as pool:
            convs = list(pool.map(lambda pair: build_conversation(m["conversation"], pair[0], pair[1]["cells"], sources, s),
                                  zip(themes, matrix)))
        for row, conv in zip(matrix, convs):
            row["conversation"] = conv

    review = None
    if s.review:
        review = review_and_revise(m, docs, sources, themes, matrix, s, warnings)
        sm = review["summary"]
        if sm["findings"] and sm["accepted"] + sm["rejected"] < sm["findings"]:
            warnings.append(f"Review: {sm['findings'] - sm['accepted'] - sm['rejected']} finding(s) without a clear "
                            "answer of the revision. Please check.")

    unverified = sum(1 for row in matrix for c in row["cells"].values() if c
                     for q in c["quotes"] if not q["verified"])
    if unverified:
        warnings.append(f"{unverified} quote(s) not found verbatim in the PDF text (verified=false). Please check.")
    fallbacks = {id(x): x for x in m.values() if isinstance(x, FallbackLLM)}
    used = sum(x.used for x in fallbacks.values())
    if used:
        warnings.append(f"{used} call(s) went to the fallback model; details in the log.")
    for t, row in zip(themes, matrix):
        if all(c is None for c in row["cells"].values()):
            warnings.append(f"{t['id']} ({t['label']}): no source addresses this theme.")

    return {
        "schema_version": SCHEMA_VERSION,
        "generated_at": datetime.now(timezone.utc).isoformat(timespec="seconds"),
        "generator": {
            "tool": "synthesis-grunge",
            "version": __version__,
            "models": {r: m[r].name for r in PIPELINE_ROLES if s.review or r not in ("review", "revise")},
            "prompts": prompts.fingerprints(prompts.SYNTHESIS_PROMPTS),
            "settings": {
                "language": s.language,
                "citation_style": s.citation_style,
                "n_themes": s.n_themes,
                "max_chars": s.max_chars,
                "max_quotes": s.max_quotes,
            },
        },
        "research_question": s.research_question,
        "layout": {"rows": "themes", "columns": "sources"},
        "themes": themes,
        "sources": sources,
        "matrix": matrix,
        "warnings": warnings,
        **({"review": review} if review else {}),
    }
