"""Title/abstract screening before the synthesis, documented according to PRISMA 2020.

Stages (terms of the PRISMA 2020 flow diagram, Page et al. 2021):

Identification
    Per [[search]]: with `bibtex = "<file>.bib"` the entries of that export are the records,
    otherwise the stated hits. PDFs that belong to no export get a generated BibTeX entry.
    Removed before screening: duplicates (within the exports, same content, DOI or title, and the
    same work found in several sources), hits without a full text (not_retrieved) and PDFs without
    text.
Screening
    Two LLM raters decide independently on title and abstract alone: include, exclude or uncertain.
    A record is included if both include it and excluded if both exclude it; in every other case a
    third rater decides (with raters = 1 a single LLM decides). Title and abstract
    come from the BibTeX entry if it has an abstract, otherwise the LLM copies them from the first
    pages of the PDF. BibTeX entries without a PDF are screened as well. Manual decisions from
    project.toml (include_files, exclude_files; PDF file names or BibTeX keys) take precedence.
Retrieval and inclusion
    Included records with a PDF go into the synthesis, which reads the full texts. Included BibTeX
    entries without a PDF are "reports not retrieved"; RETRIEVAL_FILE lists them. Put their PDFs
    into pdfs/ and run again: the PDFs are matched with the entries and enter the synthesis.
"""

from __future__ import annotations

import json
import logging
from concurrent.futures import ThreadPoolExecutor
from dataclasses import dataclass, field
from datetime import datetime, timezone
from pathlib import Path

from . import __version__, prompts
from . import bibliography as bibl
from .llm import LLM, FallbackLLM, LLMError, complete_json
from .pdf import PdfDocument, head_and_tail, load_pdfs, normalize

log = logging.getLogger(__name__)

PRISMA_FILE = "prisma.json"
RETRIEVAL_FILE = "to_retrieve.csv"
CONFLICTS_FILE = "conflicts.csv"  # conflicts of the two raters, with a column for the human decision
CONFLICTS_XLSX = "conflicts.xlsx"  # the same as an Excel workbook; decisions there win over the CSV
SCREENING_FILE = "screening.json"
DEFAULT_CRITERION = "Not related to the research question or to any of the themes"
DEFAULT_INCLUSION = "The work addresses the research question or at least one of the themes."


@dataclass
class ScreeningSettings:
    research_question: str | None
    themes: list[str]
    inclusion_criteria: list[str] = field(default_factory=list)
    exclusion_criteria: list[str] = field(default_factory=list)
    uncertain: str = "include"  # include | exclude
    include_files: list[str] = field(default_factory=list)
    exclude_files: list[str] = field(default_factory=list)
    # human decisions on rater conflicts (conflicts.csv): record (BibTeX key or file) -> decision, criterion, note
    resolved: dict = field(default_factory=dict)
    pages: int = 2
    language: str = "English"
    workers: int = 4
    search: list[dict] = field(default_factory=list)  # information sources and search strategy
    raters: int = 2  # 1: one LLM decides; 2: two raters, a third one decides conflicts


def criteria(s: ScreeningSettings) -> list[dict]:
    """E0 always applies: not related to the research question and the themes."""
    out = [{"id": "E0", "text": DEFAULT_CRITERION}]
    out += [{"id": f"E{i}", "text": t} for i, t in enumerate(s.exclusion_criteria, start=1)]
    return out


def prompt(doc: PdfDocument, s: ScreeningSettings, excerpt: str) -> str:
    return prompts.screening(doc.id, doc.path.name, s.research_question, s.themes, s.inclusion_criteria,
                             criteria(s), s.language, excerpt)


def _opt(value) -> str | None:
    if value is None:
        return None
    v = str(value).strip()
    return v if v and v.lower() not in ("null", "none", "n/a") else None


def _ask(llm: LLM, prompt_text: str, others: frozenset[str] = frozenset()) -> tuple[dict, str]:
    """Returns the JSON answer and the name of the model that actually answered (primary or fallback).
    others: models of the other raters. The fallback does not step in if it is one of them; the
    rating would no longer be independent. The rating then counts as failed (a conflict)."""
    if isinstance(llm, FallbackLLM):
        try:
            return complete_json(llm.primary, prompts.system(), prompt_text), llm.primary.name
        except LLMError as e:
            if llm.fallback.name in others:
                raise LLMError(f"{e} (fallback {llm.fallback.name} is another rater; not used)") from e
            llm.note_fallback(e)
            return complete_json(llm.fallback, prompts.system(), prompt_text), llm.fallback.name
    return complete_json(llm, prompts.system(), prompt_text), llm.name


def _model_name(llm: LLM) -> str:
    return llm.primary.name if isinstance(llm, FallbackLLM) else llm.name


def _rating(number: int, llm: LLM, prompt_text: str, valid: set[str],
            others: frozenset[str] = frozenset()) -> tuple[dict, dict]:
    """One rater's decision. A failed call is a rating with decision "error", not a crash."""
    try:
        data, model = _ask(llm, prompt_text, others)
    except LLMError as e:
        log.warning("Screening: rater %d (%s) failed: %s", number, llm.name, str(e)[:200])
        return {}, {"rater": number, "model": llm.name, "decision": "error", "criterion": None,
                    "reason": f"No answer: {str(e)[:200]}"}
    decision = str(data.get("decision", "")).strip().lower()
    if decision not in ("include", "exclude", "uncertain"):
        decision = "uncertain"
    criterion = _opt(data.get("criterion"))
    if decision == "exclude" and criterion not in valid:
        criterion = "E0"
    return data, {"rater": number, "model": model, "decision": decision,
                  "criterion": criterion if decision == "exclude" else None,
                  "reason": _opt(data.get("reason")) or "",
                  "relevant_themes": [str(t) for t in data.get("relevant_themes") or [] if str(t).strip()]}


def _consensus(ratings: list[dict], raters: list[LLM], number_needed: int, ask) -> tuple[dict, str]:
    """Agreement rule. Returns (deciding rating, how)."""
    r1 = ratings[0]
    if number_needed == 1:
        return r1, "single rater"
    r2 = ratings[1]
    if r1["decision"] == r2["decision"] and r1["decision"] in ("include", "exclude"):
        return r1, "agreement"
    if len(raters) < 3:
        return {"decision": "uncertain", "criterion": None,
                "reason": f"Raters 1 and 2 disagree ({r1['decision']} / {r2['decision']}); no third rater"}, "conflict"
    r3 = ask(3, raters[2])
    ratings.append(r3)
    if r3["decision"] == "error":
        return {"decision": "uncertain", "criterion": None, "reason": "Third rater gave no answer"}, "rater 3"
    return r3, "rater 3"


def _screen_one(raters: list[LLM], doc: PdfDocument, s: ScreeningSettings, excerpt: str | None = None) -> dict:
    excerpt = excerpt if excerpt is not None else head_and_tail(doc.pages, head=s.pages)
    text = prompt(doc, s, excerpt)
    valid = {c["id"] for c in criteria(s)}
    answers: dict[int, dict] = {}

    names = [_model_name(r) for r in raters]

    def ask(number: int, llm: LLM) -> dict:
        others = frozenset(n for i, n in enumerate(names, start=1) if i != number) if len(raters) > 1 else frozenset()
        data, rating = _rating(number, llm, text, valid, others)
        answers[number] = data
        return rating

    needed = min(s.raters, 2)
    ratings = [ask(1, raters[0])]
    if needed == 2:
        ratings.append(ask(2, raters[1]))
    decider, how = _consensus(ratings, raters, needed, ask)
    decision = decider["decision"] if decider["decision"] != "error" else "uncertain"

    # bibliographic data: from the first rater that answered (rater 1 if possible)
    data = next((answers[n] for n in sorted(answers) if answers[n]), {})
    abstract = _opt(data.get("abstract"))
    full = normalize(" ".join(doc.pages[: s.pages + 1]))
    themes = decider.get("relevant_themes") or next((r["relevant_themes"] for r in ratings
                                                     if r.get("relevant_themes")), [])
    out = {
        "title": _opt(data.get("title")),
        "abstract": abstract,
        # Did the LLM copy the abstract verbatim? (first 200 characters)
        "abstract_found_in_pdf": bool(abstract) and normalize(abstract)[:200].strip(" .") in full,
        "authors": [str(a) for a in data.get("authors") or [] if str(a).strip()],
        "year": _opt(data.get("year")),
        "doi": _opt(data.get("doi")),
        "llm_decision": decision,
        "criterion": (decider.get("criterion") or "E0") if decision == "exclude" else None,
        "reason": decider.get("reason") or "",
        "relevant_themes": themes,
    }
    if s.raters > 1:
        out["ratings"] = [{k: v for k, v in r.items() if k != "relevant_themes"} for r in ratings]
        out["consensus"] = how
    return out


def cohens_kappa(a: list[str], b: list[str]) -> float | None:
    """Cohen's kappa for two raters over the same records (nominal categories)."""
    n = len(a)
    if n == 0:
        return None
    po = sum(x == y for x, y in zip(a, b)) / n
    cats = set(a) | set(b)
    pe = sum((a.count(c) / n) * (b.count(c) / n) for c in cats)
    if pe >= 1:
        return 1.0 if po >= 1 else None
    return round((po - pe) / (1 - pe), 3)


def agreement(records: list[dict]) -> dict | None:
    """Agreement between raters 1 and 2 over the records both rated."""
    pairs = [(r["ratings"][0]["decision"], r["ratings"][1]["decision"]) for r in records
             if len(r.get("ratings") or []) >= 2
             and r["ratings"][0]["decision"] != "error" and r["ratings"][1]["decision"] != "error"]
    rated = [r for r in records if r.get("ratings")]
    if not rated:
        return None
    a = [x for x, _ in pairs]
    b = [y for _, y in pairs]
    same = sum(x == y for x, y in pairs)
    to_r3 = [r for r in rated if r.get("consensus") == "rater 3"]
    table: dict[str, int] = {}
    for x, y in pairs:
        table[f"{x} / {y}"] = table.get(f"{x} / {y}", 0) + 1
    return {
        "records_rated_by_both": len(pairs),
        "agreements": same,
        "agreement_percent": round(100 * same / len(pairs), 1) if pairs else None,
        "cohens_kappa": cohens_kappa(a, b),
        # prevalence-adjusted bias-adjusted kappa (Byrt et al. 1993) for k categories: (k*po - 1) / (k - 1)
        "pabak": round((3 * same / len(pairs) - 1) / 2, 3) if pairs else None,
        "decisions_rater1_rater2": dict(sorted(table.items())),
        "conflicts_to_rater3": len(to_r3),
        "rater3_include": sum(1 for r in to_r3 if r["llm_decision"] == "include"),
        "rater3_exclude": sum(1 for r in to_r3 if r["llm_decision"] == "exclude"),
        "rater3_uncertain": sum(1 for r in to_r3 if r["llm_decision"] == "uncertain"),
        "conflicts_without_rater3": sum(1 for r in rated if r.get("consensus") == "conflict"),
        "conflicts_resolved_manually": sum(1 for r in rated if r.get("resolved_conflict")),
        "rating_errors": sum(1 for r in rated for x in r["ratings"] if x["decision"] == "error"),
        "fallback_answers": sum(1 for r in rated for x in r["ratings"]
                                if x["decision"] != "error" and x.get("expected_model")
                                and x["model"] != x["expected_model"]),
    }


def screen(raters: LLM | list[LLM], pdf_dir: Path, s: ScreeningSettings, project: str | None = None,
           bib: dict | None = None) -> dict:
    """raters: one LLM or the list [rater 1, rater 2, rater 3]; s.raters decides how many decide.
    bib: result of bibliography.match(). Then BibTeX entries without a PDF are screened as well,
    and records with an abstract in their BibTeX entry are screened on that abstract."""
    raters = list(raters) if isinstance(raters, (list, tuple)) else [raters]
    if s.raters > 1 and len(raters) < 2:
        raise ValueError("Screening with two raters needs two models")
    raters = raters[:3] if s.raters > 1 else raters[:1]
    if not s.research_question and not s.themes and not s.inclusion_criteria:
        raise ValueError("Screening needs a research question, themes or inclusion criteria "
                         "(project.toml: [synthesis] research_question / themes, [screening] inclusion_criteria).")
    docs = load_pdfs(pdf_dir)
    names = {d.path.name for d in docs}
    keys = {m["file"]: m["key"] for m in bib["matched"]} if bib else {}
    entry_keys = {e["key"] for e in bib["unmatched_entries"]} if bib else set()
    for f in s.include_files + s.exclude_files:
        if f not in names and f not in entry_keys and f not in keys.values():
            log.warning("Screening: %s from include_files/exclude_files is neither a PDF in %s nor a BibTeX key",
                        f, pdf_dir)

    generated = {m["file"]: m for m in bib["matched"] if m.get("generated")} if bib else {}
    by_key = bibl.entries_by_key(bib) if bib else {}

    records: list[dict] = []
    seen_hash: dict[str, str] = {}
    to_screen: list[tuple[PdfDocument, dict, str | None]] = []
    for doc in docs:
        rec = {"id": doc.id, "file": doc.path.name, "sha256": doc.sha256, "page_count": len(doc.pages)}
        entry = by_key.get(keys.get(doc.path.name, ""))
        if doc.path.name in keys:
            rec["bibtex_key"] = keys[doc.path.name]
        if doc.path.name in generated:
            rec["bibtex_generated"] = True
            rec["bibtex_needs_check"] = generated[doc.path.name]["needs_check"]
        records.append(rec)
        if bib is not None and doc.has_text and doc.path.name not in keys:
            rec.update(stage="no_bib_entry", decided_by="automation", reason="Not matched with a BibTeX entry")
        elif doc.sha256 in seen_hash:
            # the same file twice in pdfs/ (e.g. downloaded twice): not a record of its own
            rec.update(stage="removed_duplicate", duplicate_of=seen_hash[doc.sha256], decided_by="automation",
                       file_copy=True, reason="Identical copy of another file in pdfs/ (same SHA-256); not counted")
        elif not doc.has_text and not (entry and entry.get("abstract")):
            rec.update(stage="removed_other", decided_by="automation",
                       reason="No extractable text (scan without text layer?)")
        else:
            seen_hash[doc.sha256] = doc.id
            use_bib = bool(entry and entry.get("abstract") and not generated.get(doc.path.name))
            if use_bib:  # same prompt as before the PDF was there: same (cached) decision
                to_screen.append((_entry_doc(rec["bibtex_key"]), rec, bibl.record_text(entry)))
            else:
                to_screen.append((doc, rec, None))

    # BibTeX entries without a PDF: screened on their title and abstract
    for e in bib["unmatched_entries"] if bib else []:
        entry = by_key[e["key"]]
        rec = {"id": None, "file": None, "bibtex_key": e["key"], "source_file": e["source_file"],
               "title": e["title"], "doi": e["doi"]}
        records.append(rec)
        if not e["title"] and not entry.get("abstract"):
            rec.update(stage="removed_other", decided_by="automation", reason="BibTeX entry without title and abstract")
            continue
        to_screen.append((_entry_doc(e["key"]), rec, bibl.record_text(entry)))

    log.info("Screening: %d records, %d to screen", len(records), len(to_screen))
    with ThreadPoolExecutor(max_workers=s.workers) as pool:
        results = list(pool.map(lambda t: _screen_one(raters, t[0], s, t[2]), to_screen))
    for res in results:  # remember which model a rater should have been (fallback check)
        for x in res.get("ratings", []):
            x["expected_model"] = _model_name(raters[x["rater"] - 1])

    by_doi: dict[str, str] = {}
    by_title: dict[str, str] = {}
    for (doc, rec, excerpt), res in zip(to_screen, results):
        if excerpt is not None:  # title and abstract from the BibTeX entry, not from the LLM
            entry = by_key[rec["bibtex_key"]]
            res.update(title=bibl.clean_text(entry.get("title")) or res["title"],
                       abstract=bibl.clean_text(entry.get("abstract")) or None,
                       abstract_found_in_pdf=None,
                       abstract_source="bibtex" if entry.get("abstract") else "none (BibTeX entry without abstract)",
                       year=entry.get("year") or res["year"],
                       doi=bibl.norm_doi(entry.get("doi")) or res["doi"])
            if entry.get("author"):
                res["authors"] = [a.strip() for a in bibl.clean_text(entry["author"]).split(" and ") if a.strip()]
        else:
            res["abstract_source"] = "pdf"
        rec.update(res)
        ref = rec["id"] or rec["bibtex_key"]
        doi = bibl.norm_doi(res["doi"] or "")
        title = normalize(res["title"] or "")
        dup = (doi and by_doi.get(doi)) or (len(title) > 20 and by_title.get(title))
        if dup:
            rec.update(stage="removed_duplicate", duplicate_of=dup, decided_by="automation",
                       reason="Same DOI or title as " + dup)
            continue
        if doi:
            by_doi[doi] = ref
        if title:
            by_title[title] = ref

        name = rec["file"] or rec["bibtex_key"]
        # your decision in conflicts.xlsx/.csv stands, even if the raters agree in a later run
        human = s.resolved.get(rec.get("bibtex_key") or "") or s.resolved.get(rec.get("file") or "")
        if human and name not in s.exclude_files + s.include_files and rec.get("bibtex_key") not in s.exclude_files + s.include_files:
            votes = " / ".join(x["decision"] for x in res.get("ratings") or [])
            conflict = res.get("consensus") == "conflict"
            rec.update(stage="included" if human["decision"] == "include" else "excluded", decision=human["decision"],
                       decided_by="human", resolved_conflict=conflict,
                       criterion=(human.get("criterion") or "E0") if human["decision"] == "exclude" else None,
                       reason=(f"Conflict of the raters ({votes}) resolved manually (conflicts file)" if conflict else
                               f"Decided manually in the conflicts file (raters now: {votes})")
                              + (f": {human['note']}" if human.get("note") else ""))
        elif name in s.exclude_files or (rec.get("bibtex_key") and rec["bibtex_key"] in s.exclude_files):
            rec.update(stage="excluded", decision="exclude", decided_by="human", criterion=rec.get("criterion"),
                       reason="Excluded manually (exclude_files). LLM: " + res["llm_decision"])
        elif name in s.include_files or (rec.get("bibtex_key") and rec["bibtex_key"] in s.include_files):
            rec.update(stage="included", decision="include", decided_by="human",
                       reason="Included manually (include_files). LLM: " + res["llm_decision"])
        else:
            decision = res["llm_decision"]
            final = s.uncertain if decision == "uncertain" else decision
            rec.update(stage="included" if final == "include" else "excluded", decision=final, decided_by="automation")
            if decision == "uncertain" and final == "exclude":
                rec["criterion"] = rec.get("criterion") or "E0"
    return build_report(records, s, [_model_name(r) for r in raters], project, bib)


OTHER_SOURCES = "Other sources (PDFs not in the BibTeX export; entry generated)"


def _entry_doc(key: str) -> PdfDocument:
    """Stands for a record screened on its BibTeX entry. The prompt then depends only on the entry,
    not on whether its PDF is already in pdfs/; a later run reuses the cached decision."""
    return PdfDocument(id=key, path=Path(f"BibTeX entry {key} (no PDF)"), sha256="", pages=[])


def _identification(records: list[dict], s: ScreeningSettings, bib: dict | None) -> tuple[dict, dict, dict, str | None]:
    """Returns (records_identified, other_reasons_detail, duplicates_detail, consistency_note).

    Records per source: the entries of its BibTeX export(s) (`bibtex` in [[search]]) or its hits.
    PDFs without an entry of an export belong to the searches without export; without such a search
    they count as other sources. Duplicates are what is left of the identified records after the
    other removals and the screened records; this includes the same work found in two sources."""
    other: dict[str, int] = {}
    notes: list[str] = []
    in_flow = [r for r in records if r.get("stage") != "no_bib_entry" and not r.get("file_copy")]
    pdf_records = [r for r in in_flow if r.get("file")]
    per_file = (bib or {}).get("entries_per_file", {})
    bib_files = list(per_file)
    claimed = {f for x in s.search for f in x.get("bibtex") or []}
    for f in claimed - set(bib_files):
        notes.append(f"[[search]] names {f}, but there is no such file in pdfs/.")
    from_export = [r for r in pdf_records if r.get("bibtex_key") and not r.get("bibtex_generated")]
    loose_pdfs = len(pdf_records) - len(from_export)  # PDFs that belong to no export

    identified: dict[str, int] = {}
    hits_based = [x for x in s.search if not x.get("bibtex") and x.get("hits") is not None]
    open_sources = [x for x in s.search if not x.get("bibtex") and x.get("hits") is None]
    for x in s.search:
        if x.get("bibtex"):
            identified[x["source"]] = sum(per_file.get(f, 0) for f in x["bibtex"])
            if x.get("hits") is not None and x["hits"] != identified[x["source"]]:
                notes.append(f"{x['source']}: project.toml states {x['hits']} hits, the BibTeX export contains "
                             f"{identified[x['source']]} entries.")
        elif x.get("hits") is not None:
            identified[x["source"]] = x["hits"]
            if x.get("not_retrieved"):
                key = f"{x.get('not_retrieved_reason') or 'Full text not available'} ({x['source']})"
                other[key] = other.get(key, 0) + x["not_retrieved"]
    unclaimed = [f for f in bib_files if f not in claimed]
    if unclaimed:
        label = (s.search[0]["source"] if len(s.search) == 1 and not s.search[0].get("bibtex")
                 and s.search[0].get("hits") is None else "BibTeX: " + ", ".join(unclaimed))
        identified[label] = identified.get(label, 0) + sum(per_file[f] for f in unclaimed)
        if len(s.search) == 1 and s.search[0].get("hits") is not None and not s.search[0].get("bibtex"):
            # old style: one search, hits stated, export without `bibtex` key: the export is that search
            identified.pop(s.search[0]["source"], None)
            identified.pop(label, None)
            identified[s.search[0]["source"]] = sum(per_file[f] for f in unclaimed)
            other = {}
            hits = s.search[0]["hits"]
            if hits != identified[s.search[0]["source"]]:
                notes.append(f"project.toml states {hits} hits, but the BibTeX files contain "
                             f"{identified[s.search[0]['source']]} entries. "
                             "Please check hits in [[search]] or the BibTeX export.")
            hits_based = []
    if loose_pdfs and not hits_based:
        if len(open_sources) == 1:
            identified[open_sources[0]["source"]] = loose_pdfs
        elif not identified:
            identified["project_pdf_folder"] = loose_pdfs
        else:
            identified[OTHER_SOURCES] = loose_pdfs
    elif not identified:
        identified["project_pdf_folder"] = len(pdf_records)

    no_text = sum(1 for r in in_flow if r.get("stage") == "removed_other" and r.get("file"))
    if no_text:
        other["No extractable text in the PDF"] = no_text
    no_data = sum(1 for r in in_flow if r.get("stage") == "removed_other" and not r.get("file"))
    if no_data:
        other["BibTeX entry without title and abstract"] = no_data

    screened = sum(1 for r in in_flow if r.get("stage") in ("included", "excluded"))
    observed = {"within BibTeX exports": (bib or {}).get("duplicate_entries_removed", 0),
                "same content, DOI or title": sum(1 for r in in_flow if r.get("stage") == "removed_duplicate")}
    rest = sum(identified.values()) - sum(other.values()) - screened - sum(observed.values())
    if rest > 0:
        observed["same work in several sources (inferred)"] = rest
        if hits_based:
            notes.append(f"{rest} identified records are neither screened nor otherwise removed; they are counted "
                         "as the same work found in several sources. If PDFs are missing, state them as "
                         "not_retrieved in [[search]].")
    elif rest < 0:
        notes.append(f"{-rest} more records were screened than identified, e.g. PDFs that come from no documented "
                     "search. Please check pdfs/ and hits in [[search]].")
    return identified, other, observed, " ".join(notes) or None


def build_report(records: list[dict], s: ScreeningSettings, model: str | list[str], project: str | None,
                 bib: dict | None = None) -> dict:
    models = [model] if isinstance(model, str) else list(model)
    crit = criteria(s)
    crit_text = {c["id"]: c["text"] for c in crit}
    excluded = [r for r in records if r["stage"] == "excluded"]
    included = [r for r in records if r["stage"] == "included"]
    screened = [r for r in records if r["stage"] in ("included", "excluded")]
    with_pdf = [r for r in included if r.get("file")]
    without_pdf = [r for r in included if not r.get("file")]
    by_reason: dict[str, int] = {}
    for r in excluded:
        key = f"{r['criterion']}: {crit_text.get(r['criterion'], '')}" if r.get("criterion") else "manual, no criterion"
        by_reason[key] = by_reason.get(key, 0) + 1
    humans = sum(1 for r in screened if r.get("decided_by") == "human")
    identified, other, duplicates, note = _identification(records, s, bib)
    files = [r for r in records if r.get("file")]
    from_bib = sum(1 for r in screened if r.get("abstract_source") == "bibtex")
    title_only = sum(1 for r in screened if str(r.get("abstract_source", "")).startswith("none"))
    not_retrieved = len(without_pdf)
    studies = len(with_pdf)
    return {
        "schema": "synthesis-grunge/prisma-1.0",
        "generated_at": datetime.now(timezone.utc).isoformat(timespec="seconds"),
        "generator": {"tool": "synthesis-grunge", "version": __version__},
        "project": project,
        "research_question": s.research_question,
        "themes": s.themes,
        "information_sources": s.search,
        "bibliography": bibl.public(bib) if bib else None,
        "eligibility_criteria": {
            "inclusion": s.inclusion_criteria or [DEFAULT_INCLUSION],
            "exclusion": crit,
            "uncertain_policy": s.uncertain,
        },
        "selection_process": {
            "prompts": prompts.fingerprints(prompts.SCREENING_PROMPTS),
            "stage": "Title/abstract screening",
            "basis": (f"Title and abstract: from the BibTeX entry if it has an abstract ({from_bib} records), "
                      f"otherwise copied by the LLM from the first {s.pages} pages of the PDF "
                      f"({len(screened) - from_bib - title_only} records); "
                      f"BibTeX entries without abstract and without PDF: title only ({title_only} records)"),
            "automation_tool": ", ".join(models),
            "raters": [{"rater": i, "model": m, "role": ("decides conflicts" if i == 3 else "screens every record")}
                       for i, m in enumerate(models, start=1)],
            "reviewers": {"automation": len(models), "human_decisions": humans},
            "description": (
                "An LLM assessed each record once on title and abstract against the research question, "
                "the themes and the criteria. Uncertain cases were handled according to uncertain_policy. "
                "Manual decisions in project.toml take precedence over the LLM decision."
                if len(models) == 1 else
                "Two LLM raters assessed each record independently on title and abstract against the research "
                "question, the themes and the criteria, with the same prompt. A record was included if both "
                "raters included it and excluded if both excluded it. In every other case (disagreement, or "
                "uncertain from at least one rater) "
                + ("a third LLM rater decided; if it was uncertain as well, uncertain_policy applied"
                   if len(models) > 2 else
                   "a human reviewer decided (conflicts.csv); conflicts not yet decided counted as uncertain, and "
                   "uncertain_policy applied")
                + ". Manual decisions in project.toml "
                  "take precedence over the LLM decisions."),
        },
        "flow": {
            "identification": {
                "records_identified": identified,
                "records_removed_before_screening": {
                    "duplicates": sum(duplicates.values()),
                    "duplicates_detail": {k: v for k, v in duplicates.items() if v},
                    "marked_ineligible_by_automation": 0,
                    "other_reasons": sum(other.values()),
                    "other_reasons_detail": other,
                },
                "pdfs_in_project": len(files),
                "file_copies_ignored": sum(1 for r in records if r.get("file_copy")),
                "pdfs_without_bib_entry": sum(1 for r in records if r["stage"] == "no_bib_entry"),
                "consistency_note": note,
            },
            "screening": {
                "records_screened": len(screened),
                "records_screened_on_bibtex_abstract": from_bib,
                "records_screened_on_title_only": title_only,
                "records_excluded": {
                    "total": len(excluded),
                    "by_automation": sum(1 for r in excluded if r.get("decided_by") == "automation"),
                    "by_human": sum(1 for r in excluded if r.get("decided_by") == "human"),
                    "by_reason": by_reason,
                },
                "uncertain_records": sum(1 for r in screened if r.get("llm_decision") == "uncertain"),
                "rater_agreement": agreement(screened),
                "reports_sought_for_retrieval": len(included),
                "reports_not_retrieved": not_retrieved,
                "reports_assessed_for_eligibility": studies,
                "reports_excluded": {"total": 0, "note": "No separate full-text assessment; the synthesis reads the full texts."},
            },
            "included": {"studies": studies, "reports": studies},
        },
        "records": records,
        "processed_files": [r["file"] for r in files],
        "excluded_files": [r["file"] for r in files if r["stage"] != "included"],
        "included_files": [r["file"] for r in with_pdf],
        "included_entries_without_pdf": [r["bibtex_key"] for r in without_pdf],
    }


def summary_lines(report: dict) -> list[str]:
    f = report["flow"]
    ident = f["identification"]
    rm = ident["records_removed_before_screening"]
    ex = f["screening"]["records_excluded"]
    lines = [
        f"Identified: {sum(ident['records_identified'].values())} records",
        f"Removed before screening: {rm['duplicates']} duplicates, {rm['other_reasons']} for other reasons"
        + "".join(f"\n    {n} x {r}" for r, n in rm.get("other_reasons_detail", {}).items()),
    ]
    if ident.get("pdfs_without_bib_entry"):
        lines.append(f"Not screened (PDF without BibTeX entry): {ident['pdfs_without_bib_entry']}")
    lines.append(f"Screened: {f['screening']['records_screened']}  ->  excluded: {ex['total']} "
                 f"(LLM {ex['by_automation']}, manual {ex['by_human']}); uncertain: {f['screening']['uncertain_records']}")
    lines += [f"    {n} x {reason}" for reason, n in ex["by_reason"].items()]
    sc = f["screening"]
    ag = sc.get("rater_agreement")
    if ag:
        open_ = ag["conflicts_without_rater3"] - ag.get("conflicts_resolved_manually", 0)
        conflicts = (f"rater 3 decided {ag['conflicts_to_rater3']} conflicts ({ag['rater3_include']} in, "
                     f"{ag['rater3_exclude']} out, {ag['rater3_uncertain']} uncertain)"
                     if not ag["conflicts_without_rater3"] else
                     f"{ag['conflicts_without_rater3']} conflicts: {ag.get('conflicts_resolved_manually', 0)} decided "
                     f"by you, {open_} open, counted as uncertain "
                     f"({(report.get('eligibility_criteria') or {}).get('uncertain_policy', 'include')}d)")
        lines.append(f"Raters 1 and 2: agreement {ag['agreement_percent']} % on {ag['records_rated_by_both']} records, "
                     f"Cohen's kappa {ag['cohens_kappa']}, PABAK {ag.get('pabak')}; {conflicts}")
        if open_:
            lines.append(f"    open conflicts: decide them in {CONFLICTS_XLSX} (column decision: include or exclude)")
        if ag["rating_errors"]:
            lines.append(f"    ratings without answer: {ag['rating_errors']} (see screening.json)")
        if ag["fallback_answers"]:
            lines.append(f"    answered by the fallback model instead of the rater's model: {ag['fallback_answers']}")
    if sc.get("records_screened_on_bibtex_abstract"):
        lines.append(f"    screened on the abstract of the BibTeX entry: {sc['records_screened_on_bibtex_abstract']}")
    if sc["reports_not_retrieved"]:
        lines.append(f"Included without PDF (reports not retrieved): {sc['reports_not_retrieved']}")
    lines.append(f"Included (with full text, go into the synthesis): {f['included']['studies']}")
    if sc["reports_not_retrieved"]:
        lines.append(f"Full texts still to retrieve: see {RETRIEVAL_FILE}")
    if ident.get("consistency_note"):
        lines.append("Check: " + ident["consistency_note"])
    return lines


def write_retrieval_list(report: dict, bib: dict | None, path: Path) -> int:
    """CSV of the included BibTeX entries without a PDF: the full texts still to retrieve."""
    import csv

    by_key = bibl.entries_by_key(bib) if bib else {}
    rows = [r for r in report["records"] if r["stage"] == "included" and not r.get("file")]
    with path.open("w", encoding="utf-8", newline="") as f:
        w = csv.writer(f)
        w.writerow(["bibtex_key", "authors", "year", "title", "doi", "url", "source_file", "reason"])
        for r in rows:
            e = by_key.get(r["bibtex_key"], {})
            url = bibl.clean_text(e.get("url") or e.get("urn") or "")
            w.writerow([r["bibtex_key"], "; ".join(r.get("authors") or []), r.get("year") or "", r.get("title") or "",
                        r.get("doi") or "", url, r.get("source_file") or "", r.get("reason") or ""])
    return len(rows)


CONFLICT_COLUMNS = ["decision", "criterion", "note", "record", "open", "title", "year", "authors",
                    "rater1", "rater1_reason", "rater2", "rater2_reason", "abstract", "doi", "file"]
_YES = {"include": "include", "in": "include", "i": "include", "ein": "include", "ja": "include", "yes": "include",
        "exclude": "exclude", "out": "exclude", "e": "exclude", "aus": "exclude", "nein": "exclude", "no": "exclude"}


def _decision_rows(rows, name: str, decisions: dict, problems: list) -> None:
    for n, row in rows:
        raw = str(row.get("decision") or "").strip().lower()
        record = str(row.get("record") or "").strip()
        if not raw:
            continue
        if raw not in _YES or not record:
            problems.append(f"{name} line {n}: decision '{row.get('decision')}' not understood (include or exclude)")
            continue
        decisions[record] = {"decision": _YES[raw],
                             "criterion": str(row.get("criterion") or "").strip().upper() or None,
                             "note": str(row.get("note") or "").strip()}


def read_conflict_decisions(path: Path, xlsx: Path | None = None) -> tuple[dict, list[str]]:
    """Human decisions on conflicts: record -> {decision, criterion, note}. Reads conflicts.csv and, next to it,
    conflicts.xlsx; a decision in the workbook wins. Returns (decisions, problems)."""
    import csv

    decisions, problems = {}, []
    if path.is_file():
        with path.open(encoding="utf-8-sig", newline="") as f:
            header = f.readline()
            f.seek(0)
            # Excel with German settings saves with ";" or tabs
            delimiter = max((",", ";", "\t"), key=header.count)
            _decision_rows(enumerate(csv.DictReader(f, delimiter=delimiter), start=2), path.name, decisions, problems)
    xlsx = xlsx or path.with_name(CONFLICTS_XLSX)
    if xlsx.is_file():
        try:
            from openpyxl import load_workbook

            ws = load_workbook(xlsx, read_only=True, data_only=True).worksheets[0]
            rows = ws.iter_rows(values_only=True)
            head = [str(h or "").strip() for h in next(rows, [])]
            _decision_rows(((n, dict(zip(head, r))) for n, r in enumerate(rows, start=2)), xlsx.name,
                           decisions, problems)
        except Exception as e:  # an open or damaged workbook must not stop the screening
            problems.append(f"{xlsx.name} could not be read ({type(e).__name__}: {e}); its decisions are ignored")
    return decisions, problems


def write_conflicts(report: dict, path: Path, previous: dict | None = None, xlsx: Path | None = None) -> int:
    """CSV of the rater conflicts with columns for the human decision. Decisions already made are kept;
    rows you decided earlier whose raters now agree stay in the file; your decision still applies to them.
    Returns the number of conflicts still open."""
    import csv

    previous = dict(previous or {})
    rows, open_ = [], 0
    for r in report["records"]:
        if r.get("consensus") != "conflict":
            continue
        record = r.get("bibtex_key") or r.get("file")
        mine = previous.pop(record, None) or (previous.pop(r.get("file"), None) if r.get("file") else None) or {}
        ratings = {x["rater"]: x for x in r.get("ratings") or []}
        if not mine:
            open_ += 1
        rows.append([mine.get("decision", ""), mine.get("criterion") or "", mine.get("note", ""), record,
                     "" if mine else "yes", r.get("title") or "", r.get("year") or "",
                     "; ".join(r.get("authors") or []),
                     ratings.get(1, {}).get("decision", ""), ratings.get(1, {}).get("reason", ""),
                     ratings.get(2, {}).get("decision", ""), ratings.get(2, {}).get("reason", ""),
                     r.get("abstract") or "", r.get("doi") or "", r.get("file") or ""])
    for record, mine in previous.items():  # decided earlier, no longer a conflict: keep the work
        rows.append([mine["decision"], mine.get("criterion") or "", mine.get("note", ""), record,
                     "raters now agree; your decision applies", "", "", "", "", "", "", "", "", "", ""])
    if not rows:
        for f in (path, xlsx or path.with_name(CONFLICTS_XLSX)):
            if f.is_file():
                f.unlink()
        return 0
    with path.open("w", encoding="utf-8-sig", newline="") as f:
        w = csv.writer(f)
        w.writerow(CONFLICT_COLUMNS)
        w.writerows(rows)
    crit = [c["id"] for c in (report.get("eligibility_criteria") or {}).get("exclusion") or []] or ["E0"]
    write_conflicts_xlsx(rows, xlsx or path.with_name(CONFLICTS_XLSX), crit, report)
    return open_


def write_conflicts_xlsx(rows: list[list], path: Path, criteria_ids: list[str], report: dict) -> None:
    """conflicts.xlsx: the rows of conflicts.csv as a workbook to fill in, with drop-down lists for decision and
    criterion and a sheet that explains the columns and criteria."""
    try:
        from openpyxl import Workbook
        from openpyxl.styles import Alignment, Font, PatternFill
        from openpyxl.worksheet.datavalidation import DataValidation
    except ImportError:  # optional: the CSV is enough
        return
    font, bold = Font(name="Arial", size=10), Font(name="Arial", size=10, bold=True)
    fill = PatternFill("solid", fgColor="FFF59D")  # yellow: your input
    head_fill = PatternFill("solid", fgColor="E0E0E0")
    widths = {"decision": 11, "criterion": 10, "note": 30, "record": 24, "open": 10, "title": 50, "year": 7,
              "authors": 28, "rater1": 10, "rater1_reason": 50, "rater2": 10, "rater2_reason": 50,
              "abstract": 90, "doi": 24, "file": 30}
    wrap = {"note", "title", "authors", "rater1_reason", "rater2_reason", "abstract"}
    wb = Workbook()
    ws = wb.active
    ws.title = "Conflicts"
    ws.append(CONFLICT_COLUMNS)
    for row in rows:
        ws.append(row)
    for i, name in enumerate(CONFLICT_COLUMNS, start=1):
        letter = ws.cell(row=1, column=i).column_letter
        ws.column_dimensions[letter].width = widths.get(name, 15)
        for cell in ws[letter]:
            cell.font = font
            cell.alignment = Alignment(vertical="top", wrap_text=name in wrap)
            if cell.row > 1 and name in ("decision", "criterion", "note"):
                cell.fill = fill
        head = ws.cell(row=1, column=i)
        head.font, head.fill = bold, (fill if name in ("decision", "criterion", "note") else head_fill)
    ws.freeze_panes = "F2"  # decision ... open and the header stay visible
    ws.auto_filter.ref = ws.dimensions
    last = max(len(rows) + 1, 2)
    for col, values in (("A", ["include", "exclude"]), ("B", criteria_ids)):
        dv = DataValidation(type="list", formula1='"' + ",".join(values) + '"', allow_blank=True,
                            showErrorMessage=True, errorTitle="Not in the list",
                            error="Choose from the list (" + ", ".join(values) + ").")
        dv.add(f"{col}2:{col}{last}")
        ws.add_data_validation(dv)

    info = wb.create_sheet("How to")
    crit = (report.get("eligibility_criteria") or {})
    lines = [
        ("How to decide the conflicts", None),
        ("Fill in the yellow columns of the sheet Conflicts, one row per record; leave everything else as it is.", None),
        ("decision", "include or exclude (drop-down). Empty: the conflict stays open and counts as uncertain."),
        ("criterion", "for exclude: the exclusion criterion (drop-down), see below."),
        ("note", "optional: your reason; it goes into screening.json and the PRISMA documentation."),
        ("open", "yes = not decided yet. 'raters now agree; your decision applies' = decided by you earlier; "
                 "your decision still counts. Clear the decision to leave the record to the raters."),
        ("Example", "decision exclude, criterion E1, note 'Seminar room with movable furniture only'."),
        ("Then", "save this file and run: uv run sgr screen <project>. Your decisions count as manual decisions; "
                 "decisions here win over conflicts.csv. The program writes this file again and keeps them."),
        ("", None),
        ("Inclusion criteria", None),
    ]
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
    try:
        wb.save(path)
    except PermissionError:  # open in Excel: keep the user's file, the CSV is current
        log.warning("%s is open in another program and was not rewritten", path.name)


def write(report: dict, path: Path) -> None:
    path.write_text(json.dumps(report, ensure_ascii=False, indent=2), encoding="utf-8")
