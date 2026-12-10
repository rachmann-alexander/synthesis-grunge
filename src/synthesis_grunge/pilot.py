"""Pilot check of the automated screening against a human (sgr pilot).

1. `sgr pilot <project>` draws a stratified random sample from the current screening: records the automation
   included (include, or uncertain under uncertain = "include") and records it excluded. It writes pilot.xlsx
   with title and abstract only, blind to the ratings; the strata stay in screening/pilot_sample.json.
2. You screen the sample in pilot.xlsx (column decision: include or exclude).
3. `sgr pilot <project> --evaluate` compares your decisions with rater 1, rater 2 and the final automated
   decision: agreement, Cohen's kappa, records you include and the automation excludes; and, weighted by the
   strata, the estimated sensitivity of the automated screening and the number of relevant records it missed.

Your pilot decisions validate the screening; they do not change it. To include a record the automation missed,
put it into include_files in project.toml.
"""
from __future__ import annotations

import json
import random
from datetime import datetime
from pathlib import Path

PILOT_XLSX = "pilot.xlsx"          # on top of the project: you fill it in
PILOT_SAMPLE = "pilot_sample.json"  # in screening/: the sample and its strata (not shown in the sheet)
PILOT_RESULT = "pilot.json"         # in screening/: the evaluation
COLUMNS = ["decision", "note", "record", "title", "year", "authors", "abstract", "file"]
_YES = {"include": "include", "in": "include", "i": "include", "ein": "include", "ja": "include", "yes": "include",
        "exclude": "exclude", "out": "exclude", "e": "exclude", "aus": "exclude", "nein": "exclude", "no": "exclude"}


class PilotError(ValueError):
    pass


def key_of(r: dict) -> str:
    return r.get("bibtex_key") or r.get("file") or r.get("id") or ""


def automated(r: dict, policy: str) -> str | None:
    """The automated decision without any human decision: include or exclude (uncertain follows the policy)."""
    d = r.get("llm_decision")
    if d == "uncertain":
        return policy
    return d if d in ("include", "exclude") else None


def _binary(d: str | None) -> str | None:
    """A rater's decision as include/exclude; uncertain sends a record on, so it counts as include."""
    if d in ("include", "uncertain"):
        return "include"
    return "exclude" if d == "exclude" else None


def draw(report: dict, project: Path, n_included: int = 30, n_excluded: int = 70, seed: int = 1,
         force: bool = False) -> dict:
    from .project import state_dir

    sheet = project / PILOT_XLSX
    if sheet.exists() and not force:
        raise PilotError(f"{sheet} exists already (your decisions may be in it). Evaluate it with --evaluate, "
                         "or draw a new sample with --force.")
    policy = (report.get("eligibility_criteria") or {}).get("uncertain_policy", "include")
    strata: dict[str, list[dict]] = {"included": [], "excluded": []}
    for r in report.get("records", []):
        a = automated(r, policy)
        if a and key_of(r):
            strata["included" if a == "include" else "excluded"].append(r)
    rng = random.Random(seed)
    chosen = []
    for name, n in (("included", n_included), ("excluded", n_excluded)):
        pool = sorted(strata[name], key=key_of)
        for r in rng.sample(pool, min(n, len(pool))):
            chosen.append((name, r))
    if not chosen:
        raise PilotError("The screening has no records to sample from. Run sgr screen first.")
    rng.shuffle(chosen)  # mixed order: the position tells nothing about the stratum
    sample = {
        "created": datetime.now().isoformat(timespec="seconds"), "seed": seed, "uncertain_policy": policy,
        "strata": {k: len(v) for k, v in strata.items()},
        "screening_prompts": ((report.get("selection_process") or {}).get("prompts") or {}).get("set"),
        "records": [{"record": key_of(r), "stratum": name} for name, r in chosen],
    }
    (state_dir(project) / PILOT_SAMPLE).write_text(json.dumps(sample, ensure_ascii=False, indent=2), encoding="utf-8")
    _write_sheet(sheet, [r for _, r in chosen], report)
    return sample


def _write_sheet(path: Path, records: list[dict], report: dict) -> None:
    from openpyxl import Workbook
    from openpyxl.styles import Alignment, Font, PatternFill
    from openpyxl.worksheet.datavalidation import DataValidation

    font, bold = Font(name="Arial", size=10), Font(name="Arial", size=10, bold=True)
    yellow, grey = PatternFill("solid", fgColor="FFF59D"), PatternFill("solid", fgColor="E0E0E0")
    widths = {"decision": 11, "note": 30, "record": 24, "title": 50, "year": 7, "authors": 28, "abstract": 100,
              "file": 30}
    wb = Workbook()
    ws = wb.active
    ws.title = "Pilot"
    ws.append(COLUMNS)
    for r in records:
        ws.append(["", "", key_of(r), r.get("title") or "", r.get("year") or "", "; ".join(r.get("authors") or []),
                   r.get("abstract") or "(no abstract: decide on the title, or open the PDF)", r.get("file") or ""])
    for i, name in enumerate(COLUMNS, start=1):
        letter = ws.cell(row=1, column=i).column_letter
        ws.column_dimensions[letter].width = widths[name]
        for cell in ws[letter]:
            cell.font = font
            cell.alignment = Alignment(vertical="top", wrap_text=name in ("note", "title", "authors", "abstract"))
            if cell.row > 1 and name in ("decision", "note"):
                cell.fill = yellow
        head = ws.cell(row=1, column=i)
        head.font, head.fill = bold, (yellow if name in ("decision", "note") else grey)
    ws.freeze_panes = "D2"
    dv = DataValidation(type="list", formula1='"include,exclude"', allow_blank=True, showErrorMessage=True,
                        errorTitle="Not in the list", error="Choose include or exclude.")
    dv.add(f"A2:A{max(len(records) + 1, 2)}")
    ws.add_data_validation(dv)

    info = wb.create_sheet("How to")
    crit = report.get("eligibility_criteria") or {}
    lines = [("Pilot check of the screening", None),
             ("What", "A random sample of the screened records, without the ratings of the models. Decide each "
                      "record as you would without them; then the program compares."),
             ("decision", "include or exclude (drop-down), on title and abstract, by the criteria below."),
             ("note", "optional: your reason."),
             ("Then", "save, close and run: uv run sgr pilot <project> --evaluate. Your decisions here do not change "
                      "the screening; they measure it."),
             ("", None), ("Research question", None),
             ("", report.get("research_question") or ""), ("", None), ("Inclusion criteria", None)]
    lines += [(f"I{i}", c) for i, c in enumerate(crit.get("inclusion") or [], start=1)]
    lines += [("", None), ("Exclusion criteria", None)]
    lines += [(c["id"], c["text"]) for c in crit.get("exclusion") or []]
    for a, b in lines:
        info.append([a, b])
    info.column_dimensions["A"].width = 20
    info.column_dimensions["B"].width = 110
    for row in info.iter_rows():
        for cell in row:
            cell.font = font
            cell.alignment = Alignment(vertical="top", wrap_text=True)
        if row[1].value is None and row[0].value:
            row[0].font = bold
    wb.save(path)


def read_sheet(path: Path) -> tuple[dict[str, dict], list[str]]:
    from openpyxl import load_workbook

    ws = load_workbook(path, read_only=True, data_only=True).worksheets[0]
    rows = ws.iter_rows(values_only=True)
    head = [str(h or "").strip() for h in next(rows, [])]
    decisions, problems = {}, []
    for n, values in enumerate(rows, start=2):
        row = dict(zip(head, values))
        raw = str(row.get("decision") or "").strip().lower()
        record = str(row.get("record") or "").strip()
        if not raw or not record:
            continue
        if raw not in _YES:
            problems.append(f"{path.name} line {n}: decision '{row.get('decision')}' not understood")
            continue
        decisions[record] = {"decision": _YES[raw], "note": str(row.get("note") or "").strip()}
    return decisions, problems


def _compare(pairs: list[tuple[str, str]]) -> dict:
    """pairs: (human, other). Agreement, Cohen's kappa, and the two kinds of disagreement."""
    from .screening import cohens_kappa

    n = len(pairs)
    if not n:
        return {"n": 0}
    same = sum(h == o for h, o in pairs)
    return {"n": n, "agreement_percent": round(100 * same / n, 1),
            "cohens_kappa": cohens_kappa([h for h, _ in pairs], [o for _, o in pairs]),
            "human_include_other_exclude": sum(1 for h, o in pairs if h == "include" and o == "exclude"),
            "human_exclude_other_include": sum(1 for h, o in pairs if h == "exclude" and o == "include")}


def evaluate(report: dict, project: Path) -> dict:
    from .project import STATE_DIR

    sample_file = project / STATE_DIR / PILOT_SAMPLE
    sheet = project / PILOT_XLSX
    if not sample_file.is_file() or not sheet.is_file():
        raise PilotError("No pilot sample. Draw one with: sgr pilot <project>")
    sample = json.loads(sample_file.read_text(encoding="utf-8"))
    human, problems = read_sheet(sheet)
    by_key = {key_of(r): r for r in report.get("records", [])}
    policy = sample.get("uncertain_policy", "include")
    rows = []
    for s in sample["records"]:
        r, h = by_key.get(s["record"]), human.get(s["record"])
        if not r or not h:
            continue
        ratings = {x["rater"]: x["decision"] for x in r.get("ratings") or []}
        rows.append({"record": s["record"], "stratum": s["stratum"], "human": h["decision"], "note": h["note"],
                     "rater1": _binary(ratings.get(1) or r.get("llm_decision")),
                     "rater2": _binary(ratings.get(2)) if 2 in ratings else None,
                     "final": automated(r, policy), "title": r.get("title")})
    agreement = {who: _compare([(x["human"], x[who]) for x in rows if x[who]]) for who in ("rater1", "rater2", "final")}
    n_in = sum(1 for s in sample["records"] if s["stratum"] == "included")
    n_ex = sum(1 for s in sample["records"] if s["stratum"] == "excluded")
    d_in = [x for x in rows if x["stratum"] == "included"]
    d_ex = [x for x in rows if x["stratum"] == "excluded"]
    est = {}
    if d_in and d_ex:
        big_in, big_ex = sample["strata"]["included"], sample["strata"]["excluded"]
        tp = big_in * sum(x["human"] == "include" for x in d_in) / len(d_in)
        fn = big_ex * sum(x["human"] == "include" for x in d_ex) / len(d_ex)
        est = {"relevant_in_included_stratum_percent": round(100 * tp / big_in, 1) if big_in else None,
               "relevant_in_excluded_stratum_percent": round(100 * fn / big_ex, 1) if big_ex else None,
               "missed": round(fn, 1), "recall": round(100 * tp / (tp + fn), 1) if tp + fn else None,
               "note": "weighted by the size of the strata; uncertain counts as include"}
    result = {
        "evaluated": datetime.now().isoformat(timespec="seconds"), "seed": sample["seed"],
        "n": len(sample["records"]), "decided": len(rows), "n_included_stratum": n_in, "n_excluded_stratum": n_ex,
        "strata": sample["strata"], "screening_prompts": sample.get("screening_prompts"),
        "agreement": agreement, "estimate": est,
        "missed_by_automation": [{"record": x["record"], "title": x["title"], "note": x["note"]}
                                 for x in rows if x["human"] == "include" and x["final"] == "exclude"],
        "problems": problems,
    }
    (project / STATE_DIR / PILOT_RESULT).write_text(json.dumps(result, ensure_ascii=False, indent=2), encoding="utf-8")
    return result


def load_result(project: Path) -> dict | None:
    from .project import STATE_DIR

    path = project / STATE_DIR / PILOT_RESULT
    return json.loads(path.read_text(encoding="utf-8")) if path.is_file() else None


def summary_lines(res: dict) -> list[str]:
    lines = [f"Pilot check: you decided {res['decided']} of {res['n']} sampled records "
             f"({res['n_included_stratum']} from the {res['strata']['included']} records the automation included, "
             f"{res['n_excluded_stratum']} from the {res['strata']['excluded']} it excluded; seed {res['seed']})"]
    names = {"rater1": "rater 1", "rater2": "rater 2", "final": "final automated decision"}
    for who, a in res["agreement"].items():
        if a.get("n"):
            lines.append(f"  you vs {names[who]:<25} agreement {a['agreement_percent']} %, kappa {a['cohens_kappa']}, "
                         f"you include/it excludes {a['human_include_other_exclude']}, "
                         f"you exclude/it includes {a['human_exclude_other_include']}")
    est = res.get("estimate") or {}
    if est.get("recall") is not None:
        lines.append(f"  estimated sensitivity of the automated screening: {est['recall']} %; "
                     f"estimated relevant records missed: {est['missed']} (weighted by stratum)")
    for m in res["missed_by_automation"]:
        lines.append(f"  you include, the automation excluded: {m['record']} – {(m['title'] or '')[:70]}")
    if res["missed_by_automation"]:
        lines.append("  To include them: add the keys to include_files in project.toml, then screen again.")
    lines += [f"  {p}" for p in res.get("problems") or []]
    if res["decided"] < res["n"]:
        lines.append(f"  {res['n'] - res['decided']} records of the sample are not decided yet.")
    return lines
