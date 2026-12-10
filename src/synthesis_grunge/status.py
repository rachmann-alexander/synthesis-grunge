"""sgr status: where a project stands and what to do next. Reads only files; asks no model."""
from __future__ import annotations

import csv
import json
from datetime import datetime
from pathlib import Path

from . import bibliography as bibl
from . import screening as scr
from .project import MATRIX_FILE, PDF_DIR, RUN_LOG, STATE_DIR, latest_matrix


def _mtime(path: Path) -> float | None:
    return path.stat().st_mtime if path.exists() else None


def _when(ts: float | None) -> str | None:
    return datetime.fromtimestamp(ts).strftime("%Y-%m-%d %H:%M") if ts else None


def project_status(project: Path, cfg) -> dict:
    pdfs = sorted((project / PDF_DIR).glob("*.pdf")) if (project / PDF_DIR).is_dir() else []
    exports = sorted((project / PDF_DIR).glob("*.bib")) if (project / PDF_DIR).is_dir() else []
    newest_pdf = max((_mtime(p) or 0 for p in pdfs + exports), default=None)
    st = {
        "project": project.name,
        "setup": {
            "research_question": bool(cfg.synthesis.research_question),
            "themes": len(cfg.synthesis.themes),
            "themes_with_definition": len(cfg.theme_descriptions),
            "inclusion_criteria": len(cfg.screening.inclusion_criteria),
            "exclusion_criteria": len(cfg.screening.exclusion_criteria),
            "searches": len(cfg.search),
            "searches_missing_date_or_hits": [s.source for s in cfg.search
                                              if not s.searched_on or (s.hits is None and not s.bibtex)],
        },
        "pdfs": len(pdfs), "bibtex_exports": len(exports), "newest_pdf_or_export": _when(newest_pdf),
    }
    gen = project / bibl.GENERATED_FILE
    st["generated_entries_unchecked"] = gen.read_text(encoding="utf-8").count(bibl.CHECK_NOTE) if gen.is_file() else 0

    sj = project / STATE_DIR / scr.SCREENING_FILE
    if sj.is_file():
        rep = json.loads(sj.read_text(encoding="utf-8"))
        recs = rep.get("records", [])
        f = rep.get("flow", {})
        ag = (f.get("screening") or {}).get("rater_agreement") or {}
        open_ = sum(1 for r in recs if r.get("consensus") == "conflict" and r.get("decided_by") != "human")
        retrieve = project / scr.RETRIEVAL_FILE
        n_retrieve = 0
        if retrieve.is_file():
            with retrieve.open(encoding="utf-8-sig", newline="") as fh:
                n_retrieve = sum(1 for _ in csv.reader(fh)) - 1
        st["screening"] = {
            "when": _when(_mtime(sj)),
            "screened": (f.get("screening") or {}).get("records_screened"),
            "included": sum(1 for r in recs if r.get("stage") == "included"),
            "included_with_pdf": len(rep.get("included_files") or []),
            "excluded": sum(1 for r in recs if r.get("stage") == "excluded"),
            # only the generated entries of included sources need a check for the report
            "included_with_unchecked_bibtex": sorted(r.get("bibtex_key") or r.get("file") for r in recs
                                                     if r.get("stage") == "included" and r.get("bibtex_needs_check")),
            "open_conflicts": open_,
            "conflicts_decided_by_you": ag.get("conflicts_resolved_manually", 0),
            "to_retrieve": max(n_retrieve, 0),
            "agreement_percent": ag.get("agreement_percent"), "cohens_kappa": ag.get("cohens_kappa"),
            "pabak": ag.get("pabak"),
            "older_than_pdfs": bool(newest_pdf and newest_pdf > (_mtime(sj) or 0)),
            "older_than_decisions": bool((_mtime(project / scr.CONFLICTS_XLSX) or 0) > (_mtime(sj) or 0) + 5),
        }
    else:
        st["screening"] = None
    from .pilot import PILOT_RESULT, PILOT_SAMPLE, PILOT_XLSX

    res = project / STATE_DIR / PILOT_RESULT
    if res.is_file():
        r = json.loads(res.read_text(encoding="utf-8"))
        st["pilot"] = {"state": "evaluated", "when": _when(_mtime(res)), "decided": r["decided"], "n": r["n"],
                       "recall": (r.get("estimate") or {}).get("recall"),
                       "kappa_final": ((r.get("agreement") or {}).get("final") or {}).get("cohens_kappa"),
                       "older_than_sheet": (_mtime(project / PILOT_XLSX) or 0) > (_mtime(res) or 0) + 5}
    elif (project / STATE_DIR / PILOT_SAMPLE).is_file():
        st["pilot"] = {"state": "drawn", "sheet": str(project / PILOT_XLSX)}
    else:
        st["pilot"] = None

    m = latest_matrix(project)
    if m:
        data = json.loads(m.read_text(encoding="utf-8"))
        quotes = [q for row in data.get("matrix", []) for c in row.get("cells", {}).values() if c
                  for q in c.get("quotes", [])]
        log = json.loads((m.parent / RUN_LOG).read_text(encoding="utf-8")) if (m.parent / RUN_LOG).is_file() else {}
        st["latest_run"] = {
            "name": m.parent.name, "when": _when(_mtime(m)), "themes": len(data.get("themes", [])),
            "sources": len(data.get("sources", [])), "warnings": len(log.get("warnings") or data.get("warnings") or []),
            "quotes": len(quotes), "quotes_not_found": sum(1 for q in quotes if not q.get("verified")),
            "html": str(m.parent / "synthesis_matrix.html"), "tex": str(m.parent / "synthesis_matrix.tex"),
            "older_than_screening": bool(sj.is_file() and (_mtime(sj) or 0) > (_mtime(m) or 0)),
        }
    else:
        st["latest_run"] = None
    st["next_steps"] = next_steps(st)
    return st


def next_steps(st: dict) -> list[str]:
    s, p = st["setup"], st["project"]
    steps = []
    if not s["research_question"] or not s["themes"] or not s["inclusion_criteria"]:
        missing = [x for x, ok in (("research question", s["research_question"]), ("themes", s["themes"]),
                                   ("inclusion criteria", s["inclusion_criteria"])) if not ok]
        steps.append(f"You: add {', '.join(missing)} to project.toml")
    if s["searches_missing_date_or_hits"]:
        steps.append("You: complete [[search]] in project.toml (searched_on, hits) for: "
                     + ", ".join(s["searches_missing_date_or_hits"]))
    if not st["pdfs"] and not st["bibtex_exports"]:
        steps.append("You: put PDFs and BibTeX exports into pdfs/")
        return steps
    sc = st["screening"]
    if sc is None or sc["older_than_pdfs"] or sc["older_than_decisions"]:
        steps.append(f"Run: uv run sgr screen {p}")
        return steps
    if sc["open_conflicts"]:
        steps.append(f"You: decide {sc['open_conflicts']} open conflicts in conflicts.xlsx, then: uv run sgr screen {p}")
    if sc["to_retrieve"]:
        steps.append(f"You: put the {sc['to_retrieve']} PDFs of to_retrieve.csv into pdfs/, then: uv run sgr screen {p}")
    if steps and (sc["open_conflicts"] or sc["to_retrieve"]):
        return steps
    pl = st.get("pilot")
    if pl and pl["state"] == "drawn":
        steps.append(f"You: decide the records in pilot.xlsx, then: uv run sgr pilot {p} --evaluate")
    elif pl and pl.get("older_than_sheet"):
        steps.append(f"Run: uv run sgr pilot {p} --evaluate (pilot.xlsx changed)")
    run = st["latest_run"]
    if run is None or run["older_than_screening"]:
        steps.append(f"Run: uv run sgr build {p}")
        return steps
    todo = sc["included_with_unchecked_bibtex"]
    if todo:
        steps.append(f"You: check {len(todo)} generated entries of included sources in generated.bib: " + ", ".join(todo))
    if run["quotes_not_found"]:
        steps.append(f"You: check the {run['quotes_not_found']} quotes not found in the PDF ({run['name']}, HTML view)")
    if not steps:
        steps.append(f"Done: read {run['html']}; compile {run['tex']} with latexmk -lualatex")
    if not st.get("pilot"):
        steps.append(f"Optional: check the screening against your own decisions on a sample: uv run sgr pilot {p}")
    return steps


def format_status(st: dict) -> str:
    s = st["setup"]
    yes = lambda b: "yes" if b else "NO"  # noqa: E731
    lines = [f"Project {st['project']}",
             f"  Setup      research question {yes(s['research_question'])}, {s['themes']} themes "
             f"({s['themes_with_definition']} with definition), criteria I{s['inclusion_criteria']} / "
             f"E{s['exclusion_criteria']}, {s['searches']} searches",
             f"  Sources    {st['pdfs']} PDFs, {st['bibtex_exports']} BibTeX exports in pdfs/; "
             f"{st['generated_entries_unchecked']} generated BibTeX entries unchecked"
             + (f" ({len(st['screening']['included_with_unchecked_bibtex'])} of them for included sources)"
                if st["screening"] else "")]
    sc = st["screening"]
    if sc:
        lines.append(f"  Screening  {sc['when']}: {sc['screened']} screened, {sc['included']} included "
                     f"({sc['included_with_pdf']} with PDF), {sc['excluded']} excluded; "
                     f"conflicts open {sc['open_conflicts']}, decided by you {sc['conflicts_decided_by_you']}; "
                     f"to retrieve {sc['to_retrieve']}")
        if sc["agreement_percent"] is not None:
            lines.append(f"             raters 1/2: {sc['agreement_percent']} %, kappa {sc['cohens_kappa']}, "
                         f"PABAK {sc['pabak']}")
    else:
        lines.append("  Screening  not run yet")
    pl = st.get("pilot")
    if pl and pl["state"] == "evaluated":
        lines.append(f"  Pilot      {pl['when']}: {pl['decided']} of {pl['n']} decided; final decision kappa "
                     f"{pl['kappa_final']}, estimated sensitivity {pl['recall']} %")
    elif pl:
        lines.append("  Pilot      sample drawn, not evaluated yet (pilot.xlsx)")
    run = st["latest_run"]
    if run:
        lines.append(f"  Latest run {run['name']}: {run['themes']} themes x {run['sources']} sources, "
                     f"{run['warnings']} warnings, {run['quotes_not_found']} of {run['quotes']} quotes not found")
    else:
        lines.append("  Latest run none")
    lines.append("Next:")
    lines += [f"  - {x}" for x in st["next_steps"]]
    return "\n".join(lines)
