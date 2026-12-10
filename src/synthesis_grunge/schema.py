"""JSON schema of the synthesis matrix (draft 2020-12)."""

from __future__ import annotations

import jsonschema

SCHEMA_VERSION = "1.0"

_str_or_null = {"type": ["string", "null"]}
_id_list = {"type": "array", "items": {"type": "string", "pattern": "^S\\d+$"}}

SCHEMA: dict = {
    "$schema": "https://json-schema.org/draft/2020-12/schema",
    "$id": "https://github.com/rachmann-alexander/synthesis-grunge/schema/synthesis-matrix-1.0.json",
    "title": "Synthesis Matrix",
    "description": "Themes (rows) x sources (columns); each cell holds notes and quotes, or null.",
    "type": "object",
    "required": ["schema_version", "generated_at", "generator", "layout", "themes", "sources", "matrix"],
    "properties": {
        "schema_version": {"const": SCHEMA_VERSION},
        "generated_at": {"type": "string", "format": "date-time"},
        "generator": {
            "type": "object",
            "required": ["tool", "version", "models"],
            "properties": {
                "tool": {"type": "string"},
                "version": {"type": "string"},
                "models": {
                    "description": "Model per role (describe, themes, cells, conversation)",
                    "type": "object",
                    "additionalProperties": {"type": "string"},
                },
                "settings": {"type": "object"},
                "prompts": {
                    "description": "Version of the prompts: SHA-256 (12 hex digits) per prompt, over all, and the "
                                   "prompts that differ from the tool's defaults",
                    "type": "object",
                    "properties": {"set": {"type": "string"}, "prompts": {"type": "object"},
                                   "changed": {"type": "array", "items": {"type": "string"}}},
                },
                "config_files": {"type": "array", "items": {"type": "string"}},
            },
        },
        "project": {
            "description": "Project the matrix belongs to",
            "type": ["object", "null"],
            "properties": {
                "name": {"type": "string"},
                "description": {"type": "string"},
                "run": {"type": "string"},
            },
        },
        "bibliography": {
            "description": "Matching of PDFs with BibTeX entries; details in bibliography.json",
            "type": ["object", "null"],
            "properties": {
                "included_bib": {"type": "string"},
                "entries_total": {"type": "integer"},
                "generated_bib": {"type": "string"},
                "bib_files": {"type": "array", "items": {"type": "string"}},
                "matched": {"type": "integer", "description": "PDFs matched with an entry of the .bib files"},
                "generated": {
                    "type": "array",
                    "description": "PDFs whose BibTeX entry the program generated (best guess, see generated.bib)",
                    "items": {"type": "object", "properties": {
                        "file": {"type": "string"}, "key": {"type": "string"}, "title": {"type": "string"},
                        "needs_check": {"type": "boolean"}}},
                },
                "unmatched_pdfs": {"type": "array"},
                "unmatched_entries": {"type": "array"},
            },
        },
        "screening": {
            "description": "Result of the title/abstract screening; details in the PRISMA file",
            "type": ["object", "null"],
            "properties": {
                "prisma_file": {"type": "string"},
                "records_identified": {"type": "integer"},
                "records_screened": {"type": "integer"},
                "excluded": {"type": "integer"},
                "included": {"type": "integer"},
                "model": {"type": "string"},
                "raters": {"type": "integer"},
            },
        },
        "research_question": _str_or_null,
        "layout": {
            "type": "object",
            "required": ["rows", "columns"],
            "properties": {"rows": {"const": "themes"}, "columns": {"const": "sources"}},
        },
        "themes": {
            "type": "array",
            "items": {
                "type": "object",
                "required": ["id", "label", "description", "origin"],
                "properties": {
                    "id": {"type": "string", "pattern": "^T\\d+$"},
                    "label": {"type": "string"},
                    "description": {"type": "string"},
                    "origin": {"enum": ["user", "llm"]},
                },
            },
        },
        "sources": {
            "description": "Sources: full references, order = column order",
            "type": "array",
            "items": {
                "type": "object",
                "required": ["id", "column_label", "file", "sha256", "page_count", "citation", "text_extracted"],
                "properties": {
                    "id": {"type": "string", "pattern": "^S\\d+$"},
                    "column_label": {"type": "string"},
                    "file": {"type": "string"},
                    "sha256": {"type": "string"},
                    "page_count": {"type": "integer"},
                    "authors": {"type": "array", "items": {"type": "string"}},
                    "year": _str_or_null,
                    "title": _str_or_null,
                    "venue": _str_or_null,
                    "doi": _str_or_null,
                    "citation": {"type": "string"},
                    "summary": _str_or_null,
                    "key_concepts": {"type": "array", "items": {"type": "string"}},
                    "text_extracted": {"type": "boolean"},
                    "bibtex_key": {"type": ["string", "null"]},
                },
            },
        },
        "matrix": {
            "type": "array",
            "items": {
                "type": "object",
                "required": ["theme_id", "cells"],
                "properties": {
                    "theme_id": {"type": "string"},
                    "cells": {
                        "description": "Key = source id; null = the source does not address the theme",
                        "type": "object",
                        "patternProperties": {
                            "^S\\d+$": {
                                "oneOf": [
                                    {"type": "null"},
                                    {
                                        "type": "object",
                                        "required": ["notes", "quotes"],
                                        "properties": {
                                            "notes": {"type": "string"},
                                            "quotes": {
                                                "type": "array",
                                                "items": {
                                                    "type": "object",
                                                    "required": ["text", "page", "verified"],
                                                    "properties": {
                                                        "text": {"type": "string"},
                                                        "page": {"type": ["integer", "null"]},
                                                        "verified": {"type": "boolean"},
                                                        "match": {"enum": ["exact", "punctuation", "omission"]},
                                                    },
                                                },
                                            },
                                        },
                                    },
                                ]
                            }
                        },
                        "additionalProperties": False,
                    },
                    "conversation": {
                        "type": ["object", "null"],
                        "properties": {
                            "synthesis": {"type": "string"},
                            "agreements": {
                                "type": "array",
                                "items": {"type": "object", "properties": {"point": {"type": "string"}, "source_ids": _id_list}},
                            },
                            "disagreements": {
                                "type": "array",
                                "items": {"type": "object", "properties": {"point": {"type": "string"}, "source_ids": _id_list}},
                            },
                            "gaps": {"type": "array", "items": {"type": "string"}},
                        },
                    },
                },
            },
        },
        "warnings": {"type": "array", "items": {"type": "string"}},
        "review": {
            "type": "object",
            "description": "Review of the matrix against the full texts and its revision",
            "required": ["review_model", "revise_model", "findings", "revisions", "summary"],
            "properties": {
                "review_model": {"type": "string"},
                "revise_model": {"type": "string"},
                "assessments": {"type": "object", "additionalProperties": {"type": "string"}},
                "findings": {
                    "type": "array",
                    "items": {
                        "type": "object",
                        "required": ["id", "source_id", "theme_id", "target", "type", "comment"],
                        "properties": {
                            "id": {"type": "string"}, "source_id": {"type": "string"}, "theme_id": {"type": "string"},
                            "target": {"enum": ["cell", "synthesis"]},
                            "type": {"type": "string"}, "comment": {"type": "string"}, "suggestion": {"type": "string"},
                            "evidence": {"type": ["object", "null"]},
                            "response": {"type": "object", "properties": {"action": {"type": "string"},
                                                                          "note": {"type": "string"}}},
                        },
                    },
                },
                "revisions": {"type": "array", "items": {"type": "object"}},
                "summary": {"type": "object"},
            },
        },
    },
}


def validate(data: dict) -> list[str]:
    """Returns schema and consistency errors (empty list = valid)."""
    validator = jsonschema.Draft202012Validator(SCHEMA)
    errors = [f"{'/'.join(map(str, e.path)) or '<root>'}: {e.message}" for e in validator.iter_errors(data)]
    if errors:
        return errors
    theme_ids = {t["id"] for t in data["themes"]}
    source_ids = {s["id"] for s in data["sources"]}
    for row in data["matrix"]:
        if row["theme_id"] not in theme_ids:
            errors.append(f"matrix: unknown theme {row['theme_id']}")
        if set(row["cells"]) != source_ids:
            errors.append(f"matrix/{row['theme_id']}: cells do not match the sources")
    if [r["theme_id"] for r in data["matrix"]] != [t["id"] for t in data["themes"]]:
        errors.append("matrix: rows do not match the theme list")
    return errors
