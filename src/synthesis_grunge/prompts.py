"""Prompts of the LLM steps. The texts live in [prompts] of the configuration (synthesis-grunge.toml,
optionally project.toml); missing entries come from data/prompts.toml. Placeholders: {{name}}."""

from __future__ import annotations

import json
import re
import sys
from importlib import resources

if sys.version_info >= (3, 11):
    import tomllib
else:  # pragma: no cover
    import tomli as tomllib

# Allowed placeholders per prompt
VARIABLES: dict[str, set[str]] = {
    "system": set(),
    "bibmatch": {"doc_id", "filename", "excerpt"},
    "bibentry": {"doc_id", "filename", "excerpt"},
    "screening": {"research_question", "themes", "inclusion_criteria", "exclusion_criteria", "language",
                  "doc_id", "filename", "excerpt"},
    "describe": {"doc_id", "filename", "citation_style", "language", "excerpt"},
    "themes": {"research_question", "task", "sources", "language"},
    "themes_task_fixed": {"themes"},
    "themes_task_free": {"n_themes"},
    "cells": {"doc_id", "column_label", "part", "themes", "language", "max_quotes", "chunk"},
    "merge_notes": {"theme_label", "column_label", "language", "notes"},
    "conversation": {"theme_label", "theme_id", "theme_description", "cells", "language"},
    "review": {"doc_id", "column_label", "part", "part_note", "themes", "matrix", "language", "chunk"},
    "revise": {"theme_label", "theme_id", "theme_description", "cells", "conversation", "findings", "language"},
}

PLACEHOLDER = re.compile(r"\{\{\s*(\w+)\s*\}\}")
DEFAULT_INCLUSION = "- The work addresses the research question or at least one of the themes."


def default_templates() -> dict[str, str]:
    text = (resources.files("synthesis_grunge") / "data" / "prompts.toml").read_text(encoding="utf-8")
    return dict(tomllib.loads(text)["prompts"])


def default_toml_section() -> str:
    """The [prompts] section with comments, for synthesis-grunge.toml."""
    return (resources.files("synthesis_grunge") / "data" / "prompts.toml").read_text(encoding="utf-8")


def check_templates(templates: dict, origin: str) -> list[str]:
    """List of errors: unknown prompts, non-text values, unknown placeholders."""
    errors = []
    for name, text in templates.items():
        if name not in VARIABLES:
            errors.append(f"{origin} [prompts]: unknown prompt '{name}'. Allowed: {', '.join(VARIABLES)}")
            continue
        if not isinstance(text, str):
            errors.append(f"{origin} [prompts] {name}: must be a text")
            continue
        unknown = {m for m in PLACEHOLDER.findall(text)} - VARIABLES[name]
        if unknown:
            allowed = ", ".join(sorted(VARIABLES[name])) or "none"
            errors.append(f"{origin} [prompts] {name}: unknown placeholders {', '.join(sorted(unknown))}. "
                          f"Allowed: {allowed}")
    return errors


_templates: dict[str, str] = default_templates()
_overridden: set[str] = set()

# Prompts per step, for the fingerprints in screening.json and synthesis_matrix.json
SCREENING_PROMPTS = ("system", "screening")
SYNTHESIS_PROMPTS = ("system", "describe", "themes", "themes_task_fixed", "themes_task_free", "cells",
                     "merge_notes", "conversation", "review", "revise")


def configure(overrides: dict[str, str] | None) -> None:
    """Sets the active prompts: defaults plus overrides from the configuration."""
    global _templates, _overridden
    _templates = {**default_templates(), **(overrides or {})}
    _overridden = set(overrides or {})


def fingerprint(text: str) -> str:
    """Short SHA-256 of a prompt template (first 12 hex digits): the version of the prompt."""
    import hashlib

    return hashlib.sha256(text.encode("utf-8")).hexdigest()[:12]


def fingerprints(names=None) -> dict:
    """Version of the active prompts: {"set": hash over all, "prompts": {name: hash}, "changed": [...]}.
    "changed" lists the prompts that differ from the defaults of this version of the tool."""
    names = list(names or _templates)
    per = {n: fingerprint(_templates[n]) for n in names}
    return {"set": fingerprint("\n".join(f"{n}={per[n]}" for n in sorted(per))), "prompts": per,
            "changed": sorted(n for n in names if n in _overridden)}


def archive() -> dict:
    """All active prompt texts with their fingerprints, to keep with a run."""
    return {"fingerprints": fingerprints(), "templates": dict(_templates)}


def render(name: str, **values) -> str:
    template = _templates[name]

    def sub(m: re.Match) -> str:
        key = m.group(1)
        if key not in values:
            raise KeyError(f"Prompt {name}: placeholder {{{{{key}}}}} has no value")
        return str(values[key])

    return PLACEHOLDER.sub(sub, template)


def system() -> str:
    return _templates["system"]


def __getattr__(attr: str):
    """prompts.SYSTEM always returns the active system prompt."""
    if attr == "SYSTEM":
        return _templates["system"]
    raise AttributeError(attr)


# ---------------------------------------------------------------- individual steps

def bibmatch(doc_id: str, filename: str, excerpt: str) -> str:
    return render("bibmatch", doc_id=doc_id, filename=filename, excerpt=excerpt)


def bibentry(doc_id: str, filename: str, excerpt: str) -> str:
    return render("bibentry", doc_id=doc_id, filename=filename, excerpt=excerpt)


def screening(doc_id: str, filename: str, research_question: str | None, themes: list[str],
              inclusion: list[str], exclusion: list[dict], language: str, excerpt: str) -> str:
    return render(
        "screening",
        research_question=research_question or "(none given)",
        themes="\n".join(f"- {t}" for t in themes) or "(none given)",
        inclusion_criteria="\n".join(f"- {c}" for c in inclusion) or DEFAULT_INCLUSION,
        exclusion_criteria="\n".join(f"- {c['id']}: {c['text']}" for c in exclusion),
        language=language, doc_id=doc_id, filename=filename, excerpt=excerpt,
    )


def describe_source(doc_id: str, filename: str, excerpt: str, citation_style: str, language: str) -> str:
    return render("describe", doc_id=doc_id, filename=filename, excerpt=excerpt,
                  citation_style=citation_style, language=language)


def propose_themes(sources: list[dict], given: list[str], n_themes: int,
                   research_question: str | None, language: str) -> str:
    overview = json.dumps(
        [{"id": s["id"], "column_label": s.get("column_label"), "summary": s.get("summary"),
          "key_concepts": s.get("key_concepts", [])} for s in sources],
        ensure_ascii=False, indent=1,
    )
    if given:
        task = render("themes_task_fixed", themes="\n".join(f"- {t}" for t in given))
    else:
        task = render("themes_task_free", n_themes=n_themes)
    return render("themes", research_question=research_question or "(none given)", task=task,
                  sources=overview, language=language)


def fill_cells(doc_id: str, column_label: str, themes: list[dict], chunk: str,
               chunk_no: int, chunk_total: int, language: str, max_quotes: int) -> str:
    theme_list = json.dumps(
        [{"theme_id": t["id"], "label": t["label"], "description": t["description"]} for t in themes],
        ensure_ascii=False, indent=1,
    )
    part = f" (part {chunk_no} of {chunk_total})" if chunk_total > 1 else ""
    return render("cells", doc_id=doc_id, column_label=column_label, part=part, themes=theme_list,
                  language=language, max_quotes=max_quotes, chunk=chunk)


def merge_notes(theme_label: str, column_label: str, notes: list[str], language: str) -> str:
    return render("merge_notes", theme_label=theme_label, column_label=column_label, language=language,
                  notes="\n".join(f"- {n}" for n in notes))


def conversation(theme: dict, cells: list[dict], language: str) -> str:
    return render("conversation", theme_label=theme["label"], theme_id=theme["id"],
                  theme_description=theme["description"], language=language,
                  cells=json.dumps(cells, ensure_ascii=False, indent=1))


# Only for sources longer than one part (reading.max_chars). Empty for one-part sources, so their prompt
# stays unchanged. Without it the reviewer of one part flags quotes from the other parts as "not found".
REVIEW_PART_NOTE = (
    "\n\nThe source text below is only part {n} of {total} of this source. The matrix covers the whole "
    "source. Check only notes, statements and quotes whose content lies in this part. A note or quote you "
    "cannot find in this part may come from another part: do not report it as unsupported, inaccurate or a "
    "wrong quote. Report a theme as missing only if this part addresses it. Report at most 10 findings."
)


def review(doc_id: str, column_label: str, themes: list[dict], matrix: list[dict], chunk: str,
           chunk_no: int, chunk_total: int, language: str) -> str:
    theme_list = json.dumps(
        [{"theme_id": t["id"], "label": t["label"], "description": t["description"]} for t in themes],
        ensure_ascii=False, indent=1,
    )
    part = f" (part {chunk_no} of {chunk_total})" if chunk_total > 1 else ""
    part_note = REVIEW_PART_NOTE.format(n=chunk_no, total=chunk_total) if chunk_total > 1 else ""
    return render("review", doc_id=doc_id, column_label=column_label, part=part, part_note=part_note,
                  themes=theme_list,
                  matrix=json.dumps(matrix, ensure_ascii=False, indent=1), language=language, chunk=chunk)


def revise(theme: dict, cells: list[dict], conversation: dict | None, findings: list[dict], language: str) -> str:
    return render("revise", theme_label=theme["label"], theme_id=theme["id"],
                  theme_description=theme["description"], language=language,
                  cells=json.dumps(cells, ensure_ascii=False, indent=1),
                  conversation=json.dumps(conversation, ensure_ascii=False, indent=1) if conversation else "(none)",
                  findings=json.dumps(findings, ensure_ascii=False, indent=1))
