"""PRISMA 2020 chapter as HTML, generated from prisma.json / screening.json: search, BibTeX matching,
criteria, flow diagram and records. add_prisma() puts it into the run page (report.py);
render() makes the stand-alone screening.html. Both use the book layout from book.py.

Layout follows the template "PRISMA 2020 flow diagram for new systematic reviews which included
searches of databases and registers only" (Page MJ, et al. BMJ 2021;372:n71, CC BY 4.0).
"""

from __future__ import annotations

import html
import json
import os
from pathlib import Path

from .book import Book
from .bibliography import match_counts


def write_prisma_html(json_file: Path, pdf_dir: Path, out: Path | None = None) -> Path:
    report = json.loads(json_file.read_text(encoding="utf-8"))
    out = out or json_file.with_suffix(".html")
    pdf_base = Path(os.path.relpath(pdf_dir, out.parent)).as_posix()
    out.write_text(render(report, pdf_base), encoding="utf-8")
    return out


def _e(s) -> str:
    return html.escape(str(s if s is not None else ""))


def render_search(searches: list[dict]) -> str:
    if not searches:
        return ("<p class='note'>No search documented. Add it as [[search]] in project.toml "
                "(source, query, date_from, date_to, searched_on, filters, hits, notes).</p>")
    out = []
    for x in searches:
        period = " – ".join(p for p in (x.get("date_from"), x.get("date_to")) if p)
        if x.get("date_from") and not x.get("date_to"):
            period = f"from {x['date_from']}"
        elif x.get("date_to") and not x.get("date_from"):
            period = f"until {x['date_to']}"
        rows = []
        if x.get("query"):
            rows.append(f"<dt>Query</dt><dd><pre>{_e(x['query'])}</pre></dd>")
        if period:
            rows.append(f"<dt>Period</dt><dd>{_e(period)}</dd>")
        if x.get("searched_on"):
            rows.append(f"<dt>Searched on</dt><dd>{_e(x['searched_on'])}</dd>")
        rows.append(f"<dt>Filters</dt><dd>{_e('; '.join(x['filters'])) if x.get('filters') else 'none'}</dd>")
        if x.get("hits") is not None:
            rows.append(f"<dt>Hits</dt><dd>{_e(x['hits'])}</dd>")
        if x.get("not_retrieved"):
            rows.append(f"<dt>Not available</dt><dd>{_e(x['not_retrieved'])}"
                        f"{(' – ' + _e(x['not_retrieved_reason'])) if x.get('not_retrieved_reason') else ''}</dd>")
        if x.get("notes"):
            rows.append(f"<dt>Notes</dt><dd>{_e(x['notes'])}</dd>")
        out.append(f"<div class='search'><h3>{_e(x['source'])}</h3><dl>{''.join(rows)}</dl></div>")
    return "".join(out)


def render_bibliography(bib: dict | None, records: list[dict] | None = None) -> str:
    if not bib:
        return "<p class='note'>No BibTeX matching for this screening.</p>"
    records = records or []
    included_files = {r["file"] for r in records if r.get("stage") == "included" and r.get("file")}
    c = match_counts(bib)
    files = ", ".join(bib["bib_files"]) or "none"
    gen = bib.get("generated_bib", "generated.bib")
    h = (f"<p>BibTeX exports in pdfs/: {_e(files)} with {bib['entries_total']} entries"
         f"{(', ' + str(bib['duplicate_entries_removed']) + ' duplicates removed') if bib['duplicate_entries_removed'] else ''}. "
         f"Of the {bib['pdfs_total']} PDFs, {c['export']} matched with an export entry "
         f"({c['export_file']} by file field, {c['export_doi']} by DOI, {c['export_title']} by title), "
         f"{c['generated_earlier']} with an entry generated earlier and {c['generated_now']} with a new generated "
         f"entry (<code>{_e(gen)}</code>)"
         + (f"; {c['copies']} PDFs are identical copies of another PDF and are ignored" if c["copies"] else "")
         + f". Merged file: <code>{_e(bib['included_bib'])}</code>; model: {_e(bib.get('model', ''))}.</p>")
    if bib["unmatched_entries"]:
        h += (f"<p class='note'>{len(bib['unmatched_entries'])} export entries have no PDF; they were screened on "
              "title and abstract of the entry.</p>")
    check = [g for g in bib.get("generated", []) if g["needs_check"] and (not records or g["file"] in included_files)]
    unchecked_other = sum(1 for g in bib.get("generated", []) if g["needs_check"]) - len(check)
    if check:
        h += ("<div class='alert'><b>Generated entries to check</b> for the included sources (best guess from the PDF; "
              f"correct the entry in <code>{_e(gen)}</code> and delete its note field):<ul>"
              + "".join(f"<li><code>{_e(g['key'])}</code> {_e(g['title'])} <span class='note'>– {_e(g['file'])}</span></li>"
                        for g in check) + "</ul></div>")
    if unchecked_other and records:
        h += (f"<p class='note'>{unchecked_other} further generated entries are unchecked; their PDFs are not included, "
              "so they need no check.</p>")
    if bib["unmatched_pdfs"]:
        h += ("<div class='alert'><b>PDFs without a BibTeX entry</b> (not screened, not synthesised):<ul>"
              + "".join(f"<li>{_e(p['file'])} <span class='note'>– {_e(p['reason'])}</span></li>"
                        for p in bib["unmatched_pdfs"]) + "</ul></div>")
    if bib.get("copies"):
        h += ("<p class='note'>Identical copies ignored: "
              + "; ".join(f"{_e(x['file'])} = {_e(x['copy_of'])}" for x in bib["copies"]) + "</p>")
    return h


GROUP = {"included": "included", "excluded": "excluded", "removed_duplicate": "removed",
         "removed_other": "removed", "not_retrieved": "removed", "no_bib_entry": "unmatched"}
LABEL = {"included": "included", "excluded": "excluded", "removed_duplicate": "duplicate",
         "removed_other": "removed", "not_retrieved": "no PDF", "no_bib_entry": "no BibTeX entry"}
SOURCE_LABEL = {"bibtex": "abstract from BibTeX", "pdf": "abstract from PDF"}


def render_validation(pv: dict | None) -> str:
    """The pilot check against a human (sgr pilot --evaluate)."""
    if not pv or not pv.get("decided"):
        return ""
    names = {"rater1": "Rater 1", "rater2": "Rater 2", "final": "Final automated decision"}
    rows = "".join(
        f"<tr><td>{names[w]}</td><td>{a['n']}</td><td>{a['agreement_percent']} %</td><td>{a['cohens_kappa']}</td>"
        f"<td>{a['human_include_other_exclude']}</td><td>{a['human_exclude_other_include']}</td></tr>"
        for w, a in (pv.get("agreement") or {}).items() if a.get("n"))
    est = pv.get("estimate") or {}
    sens = (f" Weighted by stratum, the estimated sensitivity of the automated screening is {est['recall']} %; "
            f"estimated relevant records missed: {est['missed']}." if est.get("recall") is not None else "")
    missed = "".join(f"<li>{_e(m['record'])}: {_e(m.get('title') or '')}</li>" for m in pv.get("missed_by_automation") or [])
    return f"""<p><b>Pilot check against a human</b>: a person screened a stratified random sample of {pv['n']} records
blind to the ratings ({pv['n_included_stratum']} of the {pv['strata']['included']} records the automation included,
{pv['n_excluded_stratum']} of the {pv['strata']['excluded']} it excluded; seed {pv['seed']}); {pv['decided']} decided.{sens}</p>
<table class="agree"><thead><tr><th>Human vs</th><th>n</th><th>Agreement</th><th>κ</th><th>human in / it out</th>
<th>human out / it in</th></tr></thead><tbody>{rows}</tbody></table>
{('<p>Included by the human, excluded by the automation:</p><ul>' + missed + '</ul>') if missed else ''}"""


def render_agreement(ag: dict | None) -> str:
    if not ag:
        return ""
    cells = "".join(f"<tr><td>{_e(k)}</td><td>{v}</td></tr>" for k, v in ag["decisions_rater1_rater2"].items())
    extra = []
    if ag.get("rating_errors"):
        extra.append(f"ratings without answer: {ag['rating_errors']}")
    if ag.get("fallback_answers"):
        extra.append(f"answered by the fallback model: {ag['fallback_answers']}")
    conflicts = (f"Rater 3 decided {ag['conflicts_to_rater3']} conflicts: {ag['rater3_include']} included, "
                 f"{ag['rater3_exclude']} excluded, {ag['rater3_uncertain']} uncertain."
                 if not ag.get("conflicts_without_rater3") else
                 f"{ag['conflicts_without_rater3']} conflicts (no third rater): "
                 f"{ag.get('conflicts_resolved_manually', 0)} decided by a human reviewer, "
                 f"{ag['conflicts_without_rater3'] - ag.get('conflicts_resolved_manually', 0)} counted as uncertain.")
    return f"""<p><b>Agreement of raters 1 and 2</b>: {ag['agreements']} of {ag['records_rated_by_both']} records
({ag['agreement_percent']} %), Cohen's κ = {ag['cohens_kappa']}, PABAK = {ag.get('pabak')}. {conflicts}
{('<br>' + _e('; '.join(extra))) if extra else ''}</p>
<table class="agree"><thead><tr><th>Rater 1 / rater 2</th><th>Records</th></tr></thead><tbody>{cells}</tbody></table>"""


def add_prisma(book: Book, report: dict, pdf_base: str = "pdfs", all_pdfs_base: str | None = None,
               in_run: set[str] | None = None) -> None:
    """Appends the PRISMA chapter (search, matching, criteria, flow diagram, records) to the book.
    PDFs in in_run link to pdf_base (the run's copies), all others to all_pdfs_base (the project's pdfs/)."""
    all_pdfs_base = all_pdfs_base or pdf_base
    in_run = in_run or set()

    f = report["flow"]
    ident = f["identification"]
    removed = ident["records_removed_before_screening"]
    sc = f["screening"]
    excl = sc["records_excluded"]
    n_ident = sum(ident["records_identified"].values())
    sources = "".join(
        f"<div>{_e('Project PDF folder' if k == 'project_pdf_folder' else k)} (n = {v})</div>"
        for k, v in ident["records_identified"].items())
    reasons = "".join(f"<div class='sub'>{_e(r)} (n = {n})</div>" for r, n in excl["by_reason"].items())
    dup_detail = "".join(f"<div class='sub'>{_e(r)} (n = {n})</div>"
                         for r, n in removed.get("duplicates_detail", {}).items())
    other_detail = "".join(f"<div class='sub'>{_e(r)} (n = {n})</div>"
                           for r, n in removed.get("other_reasons_detail", {}).items())
    consistency = ident.get("consistency_note")
    sel = report.get("selection_process", {})
    searches = report.get("information_sources") or []
    bib = report.get("bibliography")
    parts = []
    for x in searches:
        if x.get("bibtex"):
            parts.append(f"{_e(x['source'])}: the entries of the BibTeX export {_e(', '.join(x['bibtex']))}")
        elif x.get("hits") is not None:
            parts.append(f"{_e(x['source'])}: the hits reported by the database")
        else:
            parts.append(f"{_e(x['source'])}: the PDFs in the project folder")
    if parts:
        star = "*Records per source. " + "; ".join(parts) + "."
    elif bib and bib["bib_files"]:
        star = f"*Records are the entries of the BibTeX export ({_e(', '.join(bib['bib_files']))})."
    else:
        star = "*Records were identified from the PDF folder of the project; no search is documented in project.toml."
    if bib and bib["bib_files"] and any(g for g in bib.get("generated", [])) and not any(x.get("hits") is not None
                                                                                          and not x.get("bibtex") for x in searches):
        star += " PDFs that are not in an export count as other sources and got a generated BibTeX entry."
    if ident.get("file_copies_ignored"):
        star += (f" {ident['file_copies_ignored']} PDF(s) in the project folder are identical copies of another PDF; "
                 "they are not counted.")
    if ident.get("pdfs_without_bib_entry"):
        star += (f" {ident['pdfs_without_bib_entry']} PDF(s) without a BibTeX entry are not part of the "
                 "flow and were not screened.")
    crit = report.get("eligibility_criteria", {})

    boxes = f"""
<div class="flow">
  <div class="phase-head">Identification of studies via databases and registers</div>

  <div class="phase" style="grid-row: 2 / 3">Identification</div>
  <div class="box" style="grid-area: 2 / 2">
    <b>Records identified from*:</b>{sources}
  </div>
  <div class="harrow" style="grid-area: 2 / 3"></div>
  <div class="box" style="grid-area: 2 / 4">
    <b>Records removed before screening:</b>
    <div>Duplicate records removed (n = {removed['duplicates']})</div>
    {dup_detail}
    <div>Records marked as ineligible by automation tools (n = {removed['marked_ineligible_by_automation']})</div>
    <div>Records removed for other reasons (n = {removed['other_reasons']})</div>
    {other_detail}
  </div>
  <div class="varrow" style="grid-area: 3 / 2"></div>

  <div class="phase" style="grid-row: 4 / 9">Screening</div>
  <div class="box" style="grid-area: 4 / 2"><b>Records screened</b><div>(n = {sc['records_screened']})</div>
    {f"<div class='sub'>on the abstract of the BibTeX entry (n = {sc['records_screened_on_bibtex_abstract']})</div>" if sc.get('records_screened_on_bibtex_abstract') else ''}</div>
  <div class="harrow" style="grid-area: 4 / 3"></div>
  <div class="box" style="grid-area: 4 / 4">
    <b>Records excluded**</b><div>(n = {excl['total']})</div>
    <div class="sub">by automation tool (LLM) (n = {excl['by_automation']})</div>
    <div class="sub">by a human (n = {excl['by_human']})</div>
    {reasons}
  </div>
  <div class="varrow" style="grid-area: 5 / 2"></div>

  <div class="box" style="grid-area: 6 / 2"><b>Reports sought for retrieval</b><div>(n = {sc['reports_sought_for_retrieval']})</div></div>
  <div class="harrow" style="grid-area: 6 / 3"></div>
  <div class="box" style="grid-area: 6 / 4"><b>Reports not retrieved</b><div>(n = {sc['reports_not_retrieved']})</div>
    {"<div class='note'>Included BibTeX entries without a PDF; see to_retrieve.csv.</div>" if sc['reports_not_retrieved'] else ''}</div>
  <div class="varrow" style="grid-area: 7 / 2"></div>

  <div class="box" style="grid-area: 8 / 2"><b>Reports assessed for eligibility</b><div>(n = {sc['reports_assessed_for_eligibility']})</div></div>
  <div class="harrow" style="grid-area: 8 / 3"></div>
  <div class="box" style="grid-area: 8 / 4"><b>Reports excluded:</b><div>(n = {sc['reports_excluded']['total']})</div>
    <div class="note">{_e(sc['reports_excluded'].get('note', ''))}</div></div>
  <div class="varrow" style="grid-area: 9 / 2"></div>

  <div class="phase included" style="grid-row: 10 / 11">Included</div>
  <div class="box" style="grid-area: 10 / 2">
    <b>Studies included in review</b><div>(n = {f['included']['studies']})</div>

    <b>Reports of included studies</b><div>(n = {f['included']['reports']})</div>
  </div>
</div>
<p class="foot">{('<b style="color:var(--warn)">Check: ' + _e(consistency) + '</b><br>') if consistency else ''}{star}<br>
**Exclusions by automation tool: {('decision of the LLM ' + _e(sel.get('automation_tool', ''))) if len(sel.get('raters') or []) < 2 else 'agreed decision of LLM raters (' + _e(sel.get('automation_tool', '')) + ')'} on title and abstract;
exclusions by a human: manual decisions in project.toml.<br>
Source: Page MJ, et al. BMJ 2021;372:n71. doi: 10.1136/bmj.n71. Licensed under
<a href="https://creativecommons.org/licenses/by/4.0/">CC BY 4.0</a>.</p>"""

    rows = []
    for r in report["records"]:
        stage = r.get("stage", "")
        label = LABEL.get(stage, stage)
        who = {"automation": "LLM", "human": "manual"}.get(r.get("decided_by"), "")
        if stage not in ("included", "excluded"):
            who = "automatic"
        unsure = " <span class='tag'>uncertain</span>" if r.get("llm_decision") == "uncertain" else ""
        abstract = ""
        if r.get("abstract"):
            if r.get("abstract_source") == "bibtex":
                flag = " <span class='tag'>from the BibTeX entry</span>"
            elif str(r.get("abstract_source", "")).startswith("none"):
                flag = ""
            else:
                flag = "" if r.get("abstract_found_in_pdf") else " <span class='tag warn'>not verbatim in the PDF</span>"
            abstract = f"<details><summary>Abstract{flag}</summary><p>{_e(r['abstract'])}</p></details>"
        themes = ", ".join(r.get("relevant_themes") or [])
        key = f" · <code>{_e(r['bibtex_key'])}</code>" if r.get("bibtex_key") else ""
        if r.get("bibtex_needs_check"):
            key += " <span class='tag warn'>BibTeX generated – check</span>"
        elif r.get("bibtex_generated"):
            key += " <span class='tag'>BibTeX generated</span>"
        if r.get("file"):
            base = pdf_base if r["file"] in in_run or not in_run else all_pdfs_base
            title = f"<a href=\"{_e(base)}/{_e(r['file'])}\" target=\"_blank\">{_e(r.get('title') or r['file'])}</a>"
            fileinfo = f"{_e(r['file'])}{' · ' + _e(r['year']) if r.get('year') else ''}{key}"
        else:
            title = _e(r.get("title") or "")
            fileinfo = f"no PDF{key}{(' · ' + _e(r['year'])) if r.get('year') else ''}"
        votes = "".join(
            f"<div><b>R{x['rater']}</b> <span class='vote {_e(x['decision'])}'>{_e(x['decision'])}</span>"
            f"{(' ' + _e(x['criterion'])) if x.get('criterion') else ''}"
            f"<span class='file' title='{_e(x.get('reason') or '')}'> {_e(x.get('model', ''))}</span></div>"
            for x in r.get("ratings") or [])
        rows.append(f"""<tr data-group="{GROUP.get(stage, '')}">
  <td>{_e(r.get('id') or '–')}</td>
  <td><span class="state {_e(stage)}">{_e(label)}</span>{unsure}</td>
  <td>{title}<div class="file">{fileinfo}</div>{abstract}</td>
  <td>{_e(r.get('criterion') or '')}</td>
  <td>{_e(r.get('reason') or '')}{('<div class="file">Themes: ' + _e(themes) + '</div>') if themes else ''}</td>
  <td>{votes}</td>
  <td>{_e(who)}{('<div class="file">' + _e(r['consensus']) + '</div>') if r.get('consensus') else ''}</td>
</tr>""")

    raters = sel.get("raters") or []
    raters_html = ("Model: " + _e(sel.get("automation_tool", "")) if len(raters) < 2 else
                   "; ".join(f"Rater {x['rater']}: {_e(x['model'])} ({_e(x['role'])})" for x in raters))
    agreement_html = render_agreement(sc.get("rater_agreement"))
    inc = "".join(f"<li>{_e(c)}</li>" for c in crit.get("inclusion", []))
    exc = "".join(f"<li><b>{_e(c['id'])}</b>: {_e(c['text'])}</li>" for c in crit.get("exclusion", []))
    criteria = f"""<div class="crit">
  <div><b>Inclusion</b><ul>{inc}</ul><b>Exclusion</b><ul>{exc}</ul>
    <div class="note">Uncertain cases: {'included' if crit.get('uncertain_policy') == 'include' else 'excluded'}</div></div>
  <div><b>{_e(sel.get('stage', ''))}</b><p>{_e(sel.get('description', ''))}</p>
    <div class="note">Basis: {_e(sel.get('basis', ''))}<br>{raters_html} ·
    manual decisions: {_e(sel.get('reviewers', {}).get('human_decisions', 0))}</div>{agreement_html}{render_validation(report.get('human_validation'))}</div>
</div>"""
    records = f"""<div class="filters">
  <label><input type="radio" name="prisma-filter" value="" checked> all</label>
  <label><input type="radio" name="prisma-filter" value="included"> included</label>
  <label><input type="radio" name="prisma-filter" value="excluded"> excluded</label>
  <label><input type="radio" name="prisma-filter" value="removed"> removed before screening</label>
  <label><input type="radio" name="prisma-filter" value="unmatched"> PDF without BibTeX entry</label>
</div>
<div class="records-wrap"><table class="records">
<thead><tr><th>ID</th><th>Status</th><th>Title / file</th><th>Criterion</th><th>Reason</th><th>Raters</th><th>Decided by</th></tr></thead>
<tbody>
{''.join(rows)}
</tbody></table></div>"""
    counts = (f"{n_ident} records identified · {sc['records_screened']} screened · "
              f"{excl['total']} excluded · {f['included']['studies']} included · generated {_e(report.get('generated_at', ''))}")

    book.add(book.heading(1, "prisma", "Literature search and screening (PRISMA 2020)"),
             f'<div class="prisma"><p class="note">{counts}</p>',
             book.heading(2, "prisma-search", "Information sources and search strategy"), render_search(searches),
             book.heading(2, "prisma-bibtex", "Matching of PDFs and BibTeX entries"), render_bibliography(bib, report.get("records")),
             book.heading(2, "prisma-criteria", "Eligibility criteria and selection process"), criteria,
             book.heading(2, "prisma-flow", "PRISMA flow diagram"), boxes,
             book.heading(2, "prisma-records", "Records"), records, "</div>")


def render(report: dict, pdf_base: str = "pdfs") -> str:
    """Stand-alone page (screening.html) with the PRISMA chapter only."""
    book = Book()
    add_prisma(book, report, pdf_base)
    rq = report.get("research_question")
    themes = ", ".join(report.get("themes") or [])
    subtitle = " · ".join(x for x in (
        ("Research question: <b>" + _e(rq) + "</b>") if rq else "",
        ("Themes: " + _e(themes)) if themes else "") if x)
    return book.render("synthesis-grunge – " + (report.get("project") or "") + " – screening (PRISMA 2020)",
                       subtitle, CSS, SCRIPT)


CSS = r"""
  .prisma .flow { display: grid; grid-template-columns: 44px 300px 70px 340px;
           grid-template-rows: auto auto 34px auto 34px auto 34px auto 34px auto; column-gap: 0; margin-top: 8px;
           font-size: .92em; }
  .prisma .phase-head { grid-area: 1 / 2 / 2 / 5; background: var(--phase-head); border-radius: 10px; text-align: center;
                 font-weight: 600; padding: 8px; margin-bottom: 14px; }
  .prisma .phase { grid-column: 1; background: var(--phase); border-radius: 10px; writing-mode: vertical-rl;
           transform: rotate(180deg); text-align: center; font-weight: 600; margin-right: 14px; padding: 6px 0; }
  .prisma .box { border: 1.5px solid var(--strong-line); padding: 10px 12px; background: var(--box); align-self: center; }
  .prisma .box b { display: block; }
  .prisma .box .sub { padding-left: 14px; }
  .prisma .harrow { align-self: center; height: 0; border-top: 1.5px solid var(--strong-line); position: relative; margin: 0 4px; }
  .prisma .harrow::after { content: ""; position: absolute; right: -2px; top: -6.5px; border: 5.5px solid transparent;
                    border-left: 9px solid var(--strong-line); border-right: 0; }
  .prisma .varrow { justify-self: center; width: 0; border-left: 1.5px solid var(--strong-line); position: relative; }
  .prisma .varrow::after { content: ""; position: absolute; bottom: -2px; left: -6.5px; border: 5.5px solid transparent;
                    border-top: 9px solid var(--strong-line); border-bottom: 0; }
  .prisma .foot { color: var(--muted); font-size: .8em; max-width: 760px; margin-top: 18px; }
  .prisma .search { border-left: 3px solid var(--phase-head); padding: 2px 0 2px 14px; margin: 0 0 16px; max-width: 1000px; }
  .prisma .search h3 { font-size: 1em; margin: 0 0 6px; }
  .prisma .search dl { display: grid; grid-template-columns: 140px 1fr; gap: 4px 12px; margin: 0; }
  .prisma .search dt { color: var(--muted); } .prisma .search dd { margin: 0; }
  .prisma .search pre { background: var(--paper); border: 1px solid var(--line); padding: 10px 12px; margin: 0;
                 font: .85em/1.5 ui-monospace, Menlo, Consolas, monospace; white-space: pre-wrap; }
  .prisma .crit { display: grid; grid-template-columns: 1fr 1fr; gap: 24px; max-width: 1000px; }
  .prisma .crit ul { margin: 4px 0; padding-left: 18px; }
  .prisma .records-wrap { overflow-x: auto; }
  .prisma table.records { border-collapse: collapse; width: 100%; font-size: .87em; }
  .prisma table.records th, .prisma table.records td { text-align: left; vertical-align: top; padding: 7px 8px;
                 border-bottom: 1px solid var(--line); }
  .prisma table.records th { background: var(--head); }
  .prisma table.records td:first-child { white-space: nowrap; color: var(--muted); }
  .prisma .file { color: var(--muted); font-size: .9em; }
  .prisma .vote { font-weight: 600; }
  .prisma .vote.include { color: #2e7d32; } .prisma .vote.exclude { color: #c62828; }
  .prisma .vote.uncertain, .prisma .vote.error { color: #b26a00; }
  .prisma table.agree { width: auto; margin: .3em 0; } .prisma table.agree td, .prisma table.agree th { padding: 2px 10px; }
  .prisma .state { font-weight: 600; white-space: nowrap; }
  .prisma .state.included { color: var(--accent); } .prisma .state.excluded, .prisma .state.no_bib_entry { color: var(--warn); }
  .prisma .state.removed_duplicate, .prisma .state.removed_other, .prisma .state.not_retrieved { color: var(--rem); }
  .prisma .tag { font-size: .78em; border: 1px solid var(--muted); color: var(--muted); border-radius: 8px; padding: 0 6px; }
  .prisma .tag.warn { border-color: var(--warn); color: var(--warn); }
  .prisma details summary { cursor: pointer; color: var(--muted); font-size: .85em; margin-top: 4px; }
  .prisma table.records a { color: inherit; }
  .prisma .filters { margin: 6px 0 10px; display: flex; gap: 14px; font-size: .9em; flex-wrap: wrap; }
  @media print { .prisma .filters, .prisma details { display: none; } }
"""

SCRIPT = r"""
document.querySelectorAll('input[name=prisma-filter]').forEach(r => r.addEventListener('change', () => {
  const v = document.querySelector('input[name=prisma-filter]:checked').value;
  document.querySelectorAll('table.records tbody tr').forEach(tr => {
    tr.style.display = !v || tr.dataset.group === v ? '' : 'none';
  });
}));
"""
