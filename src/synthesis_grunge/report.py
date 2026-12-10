"""HTML view of a run: one page in book layout (see book.py), everything visible, numbered headings
and a table of contents that links to every section.

Chapters:
  1. Literature search and screening (PRISMA 2020), if prisma.json lies next to the matrix
  2. Synthesis matrix: overview table, one section per theme, the sources
  3. Run information: models, settings, configuration files, warnings

The page needs no external resources. Every quote links to its PDF page (relative link into the
pdfs/ folder of the project). A click in the matrix table jumps to the matching section.
"""

from __future__ import annotations

import json
import os
from pathlib import Path
from urllib.parse import quote

from . import prisma_report
from .book import Book, esc

HTML_FILE = "synthesis_matrix.html"
PRISMA_JSON = "prisma.json"


def write_report(matrix_file: Path, pdf_dir: Path, all_pdfs_dir: Path | None = None,
                 out: Path | None = None) -> Path:
    """pdf_dir: the PDFs of the synthesis (runs/<run>/pdfs/); all_pdfs_dir: the project's pdfs/ for the
    links of the other screening records (default: pdf_dir)."""
    data = json.loads(matrix_file.read_text(encoding="utf-8"))
    out = out or matrix_file.with_name(HTML_FILE)
    pdf_base = Path(os.path.relpath(pdf_dir, out.parent)).as_posix()
    all_base = Path(os.path.relpath(all_pdfs_dir or pdf_dir, out.parent)).as_posix()
    prisma_file = matrix_file.with_name(PRISMA_JSON)
    prisma = json.loads(prisma_file.read_text(encoding="utf-8")) if prisma_file.is_file() else None
    out.write_text(render_html(data, pdf_base, prisma, all_base), encoding="utf-8")
    return out


def _pdf(pdf_base: str, src: dict, page: int | None = None) -> str:
    return f"{pdf_base}/{quote(src['file'])}" + (f"#page={page}" if page else "")


def render_html(data: dict, pdf_base: str = "../../pdfs", prisma: dict | None = None,
                all_pdfs_base: str | None = None) -> str:
    themes, sources = data["themes"], data["sources"]
    to_check = {g["key"] for g in (data.get("bibliography") or {}).get("generated", []) if g.get("needs_check")}
    sources = [dict(s, bibtex_needs_check=s.get("bibtex_key") in to_check) for s in sources]
    src_by_id = {s["id"]: s for s in sources}
    row_by_id = {r["theme_id"]: r for r in data["matrix"]}
    project = data.get("project") or {}
    title = "synthesis-grunge" + (f" – {project.get('name', '')} / {project.get('run', '')}" if project else "")

    subtitle = []
    if data.get("research_question"):
        subtitle.append("Research question: <b>" + esc(data["research_question"]) + "</b>")
    subtitle.append(f"{len(themes)} themes × {len(sources)} sources")
    if data.get("screening"):
        sc = data["screening"]
        subtitle.append(f"Screening: {sc['records_identified']} records, {sc['excluded']} excluded, "
                        f"{sc['included']} included (<a href=\"#prisma-flow\">PRISMA flow diagram</a>)")
    if project.get("description"):
        subtitle.append(esc(project["description"]))

    book = Book()
    if prisma:
        synthesized = {s["file"] for s in sources}
        prisma_report.add_prisma(book, prisma, pdf_base, all_pdfs_base or pdf_base, synthesized)

    # ---- chapter: synthesis matrix
    book.add(book.heading(1, "synthesis", "Synthesis matrix"), _bib_notice(data.get("bibliography")))
    book.add(book.heading(2, "overview", "Overview: themes × sources"),
             '<p class="hint">Rows are themes, columns are sources. A green cell addresses the theme; it shows '
             'the number of quotes and the start of the note. A click on a theme, cell or column header jumps to its '
             'section below.</p>',
             MATRIX_TOOLBAR, '<div class="grid"><table id="matrix"></table></div>')

    book.add(book.heading(2, "themes", "Themes"))
    for t in themes:
        book.add(book.heading(3, f"theme-{t['id']}", f"{t['id']} · {t['label']}"),
                 _theme(t, row_by_id[t["id"]], sources, src_by_id, pdf_base, data.get("review")))

    book.add(book.heading(2, "sources", "Sources"))
    book.add("".join(_source(s, themes, row_by_id, pdf_base) for s in sources))

    # ---- chapter: run information
    book.add(book.heading(1, "run", "Run information"), _run_info(data))

    # ---- chapter: workflow of the investigation (last)
    book.add(book.heading(1, "workflow", "Workflow of the investigation"),
             '<p class="hint">How this run came about: the steps of synthesis-grunge, then the models and numbers '
             'of this run per step.</p>',
             book.heading(2, "workflow-steps", "This run, step by step"), _run_steps(data, prisma),
             book.heading(2, "workflow-diagram", "Workflow diagram"), _workflow_svg())

    payload = json.dumps({"data": {"themes": themes, "sources": sources, "matrix": data["matrix"]}},
                         ensure_ascii=False).replace("</", "<\\/")
    script = (prisma_report.SCRIPT if prisma else "") + SCRIPT.replace("__PAYLOAD__", payload)
    return book.render(title, " · ".join(subtitle), prisma_report.CSS + CSS, script)


def _bib_notice(bib: dict | None) -> str:
    if not bib:
        return ""
    check = [g for g in bib.get("generated", []) if g.get("needs_check")]
    if not (bib.get("unmatched_pdfs") or bib.get("unmatched_entries") or check):
        return ""
    h = '<div class="alert">'
    if check:
        h += (f'<div><b>Generated BibTeX entries to check</b> for {len(check)} sources of this synthesis, in '
              f'<code>{esc(bib.get("generated_bib", "generated.bib"))}</code> '
              '(correct the entry, then delete its note field):</div><ul>'
              + "".join(f"<li><code>{esc(g['key'])}</code> {esc(g.get('title', ''))} "
                        f"<span class='hint'>– {esc(g['file'])}</span></li>" for g in check) + "</ul>")
    if bib.get("unmatched_pdfs"):
        h += ("<div><b>PDFs without a BibTeX entry</b> (not part of the synthesis):</div><ul>"
              + "".join(f"<li>{esc(p['file'])} <span class='hint'>– {esc(p.get('reason', ''))}</span></li>"
                        for p in bib["unmatched_pdfs"]) + "</ul>")
    if bib.get("unmatched_entries"):
        h += ("<div><b>Included records without a PDF</b> (not part of the synthesis; put their PDFs into pdfs/, "
              "see to_retrieve.csv):</div><ul>"
              + "".join(f"<li><code>{esc(e['key'])}</code> {esc(e.get('title', ''))}"
                        f"{(' <span class=hint>doi:' + esc(e['doi']) + '</span>') if e.get('doi') else ''}</li>"
                        for e in bib["unmatched_entries"]) + "</ul>")
    return h + "</div>"


def _points(items: list[dict], src_by_id: dict) -> str:
    if not items:
        return '<p class="hint">–</p>'
    out = []
    for p in items:
        ids = ", ".join(f"{src_by_id[i]['column_label']} ({i})" if i in src_by_id else i
                        for i in p.get("source_ids") or [])
        out.append(f"<li>{esc(p['point'])} <span class='ids'>{esc(ids)}</span></li>")
    return "<ul>" + "".join(out) + "</ul>"


def _key(s: dict) -> str:
    if not s.get("bibtex_key"):
        return ""
    flag = ' <span class="badge no">generated – check</span>' if s.get("bibtex_needs_check") else ""
    return f" · <code>{esc(s['bibtex_key'])}</code>{flag}"


def _quote(q: dict, s: dict, pdf_base: str) -> str:
    link = (f'<a href="{esc(_pdf(pdf_base, s, q["page"]))}" target="_blank">open PDF p. {q["page"]}</a>'
            if q.get("page") else "page unknown")
    found = {"punctuation": "found in the PDF (punctuation or spacing differ)",
             "omission": "found in the PDF (all parts around the omission)"}.get(q.get("match"), "found verbatim in the PDF")
    badge = (f'<span class="badge ok">{found}</span>' if q.get("verified")
             else '<span class="badge no">not found in the PDF – please check</span>')
    return (f'<div class="quote{"" if q.get("verified") else " unverified"}">“{esc(q["text"])}”'
            f'<div class="src">{link}{badge}</div></div>')


def _review_block(t: dict, review: dict | None, src_by_id: dict, pdf_base: str) -> str:
    if not review:
        return ""
    findings = [f for f in review["findings"] if f["theme_id"] == t["id"]]
    rev = next((r for r in review.get("revisions", []) if r["theme_id"] == t["id"]), None)
    h = "<h5>Review against the full texts</h5>"
    if not findings:
        return h + '<p class="hint">The reviewer found nothing to correct for this theme.</p>'
    changed = []
    if rev:
        if rev["changed_cells"]:
            changed.append(f"{len(rev['changed_cells'])} cell(s) revised")
        if rev["conversation_changed"]:
            changed.append("conversation revised")
    h += (f'<p class="hint">{len(findings)} finding(s) of {esc(review["review_model"])}; worked in by '
          f'{esc(review["revise_model"])}' + (": " + ", ".join(changed) if changed else "") + ".</p>")
    for f in findings:
        src = src_by_id.get(f["source_id"], {})
        resp = f.get("response") or {}
        action = resp.get("action", "")
        badge = {"accepted": '<span class="badge ok">accepted</span>',
                 "rejected": '<span class="badge no">rejected</span>'}.get(action, f'<span class="badge no">{esc(action or "no answer")}</span>')
        h += (f'<div class="finding"><b>{f["id"]}</b> · {esc(src.get("column_label", f["source_id"]))} '
              f'<span class="ids">{f["source_id"]} · {esc(f["target"])} · {esc(f["type"])}</span> {badge}'
              f'<p>{esc(f["comment"])}' + (f' <i>Suggestion:</i> {esc(f["suggestion"])}' if f.get("suggestion") else "") + "</p>")
        ev = f.get("evidence")
        if ev:
            h += _quote(ev, src, pdf_base) if src else ""
        if resp.get("note"):
            h += f'<p class="hint">Revision: {esc(resp["note"])}</p>'
        h += "</div>"
    return h


def _theme(t: dict, row: dict, sources: list[dict], src_by_id: dict, pdf_base: str, review: dict | None = None) -> str:
    hits = [s for s in sources if row["cells"].get(s["id"])]
    origin = "given by the researcher" if t.get("origin") == "user" else "proposed by the LLM"
    h = f'<div class="theme"><p class="hint">{len(hits)} of {len(sources)} sources · {origin}</p>'
    h += f'<h5>Description</h5><p>{esc(t.get("description", ""))}</p>'
    conv = row.get("conversation")
    if conv:
        gaps = ("<ul>" + "".join(f"<li>{esc(g)}</li>" for g in conv.get("gaps") or []) + "</ul>"
                if conv.get("gaps") else '<p class="hint">–</p>')
        h += (f'<h5>Conversation between the sources</h5><p>{esc(conv.get("synthesis", ""))}</p>'
              f'<div class="cols"><div><h5>Agreements</h5>{_points(conv.get("agreements") or [], src_by_id)}</div>'
              f'<div><h5>Disagreements</h5>{_points(conv.get("disagreements") or [], src_by_id)}</div>'
              f'<div><h5>Gaps</h5>{gaps}</div></div>')
    h += _review_block(t, review, src_by_id, pdf_base)
    h += "<h5>Notes and evidence per source</h5>"
    if not hits:
        h += '<p class="hint">No source addresses this theme.</p>'
    for s in hits:
        c = row["cells"][s["id"]]
        quotes = "".join(_quote(q, s, pdf_base) for q in c.get("quotes") or []) or '<p class="hint">No verbatim quotes.</p>'
        h += (f'<div class="cell-block" id="cell-{t["id"]}-{s["id"]}"><h6>{esc(s["column_label"])} '
              f'<span class="ids">{s["id"]}{_key(s)} · <a href="#src-{s["id"]}">source</a></span></h6>'
              f'<p>{esc(c.get("notes", ""))}</p>{quotes}</div>')
    return h + "</div>"


def _source(s: dict, themes: list[dict], row_by_id: dict, pdf_base: str) -> str:
    addressed = " · ".join(
        (f'<a href="#cell-{t["id"]}-{s["id"]}">{t["id"]} ✓</a>' if row_by_id[t["id"]]["cells"].get(s["id"])
         else f'<span class="hint">{t["id"]} –</span>') for t in themes)
    h = (f'<div class="source-block" id="src-{s["id"]}"><h6>{s["id"]} · {esc(s["column_label"])}'
         f'{(" · " + esc(s["year"])) if s.get("year") else ""}</h6>'
         f'<p class="hint">{s.get("page_count", "?")} pages · {esc(s["file"])}{_key(s)}</p>'
         f'<p>{esc(s.get("citation", ""))} <a href="{esc(_pdf(pdf_base, s))}" target="_blank">open PDF</a></p>')
    if s.get("summary"):
        h += f"<p>{esc(s['summary'])}</p>"
    h += f'<p class="hint">Themes: {addressed}</p>'
    if s.get("key_concepts"):
        h += '<div class="tags">' + "".join(f"<span>{esc(k)}</span>" for k in s["key_concepts"]) + "</div>"
    return h + "</div>"


def _run_info(data: dict) -> str:
    gen = data.get("generator") or {}
    project = data.get("project") or {}
    rows = []
    if project:
        rows.append(("Project", f"{esc(project.get('name', ''))} · run {esc(project.get('run', ''))}"))
    if gen.get("version"):
        rows.append(("Generator", f"{esc(gen.get('tool', 'synthesis-grunge'))} {esc(gen['version'])}"))
    if data.get("generated_at"):
        rows.append(("Generated", esc(data["generated_at"])))
    for role, model in (gen.get("models") or {}).items():
        rows.append((f"Model: {esc(role)}", esc(model)))
    for k, v in (gen.get("settings") or {}).items():
        rows.append((esc(k.replace("_", " ")), esc(v)))
    pr = gen.get("prompts") or {}
    if pr.get("set"):
        changed = ", ".join(pr.get("changed") or []) or "none"
        rows.append(("Prompt version", f"<code>{esc(pr['set'])}</code> (texts in <code>prompts.json</code> of this run; "
                                       f"changed from the defaults: {esc(changed)})"))
    if gen.get("config_files"):
        rows.append(("Configuration", "<br>".join(f"<code>{esc(f)}</code>" for f in gen["config_files"])))
    h = '<dl class="run">' + "".join(f"<dt>{k}</dt><dd>{v}</dd>" for k, v in rows) + "</dl>"
    warnings = data.get("warnings") or []
    h += "<h5>Warnings</h5>" + ("<ul>" + "".join(f"<li>{esc(w)}</li>" for w in warnings) + "</ul>"
                                if warnings else '<p class="hint">none</p>')
    return h


def _workflow_svg() -> str:
    from importlib.resources import files

    try:
        svg = files("synthesis_grunge").joinpath("data/workflow.svg").read_text(encoding="utf-8")
    except FileNotFoundError:
        return '<p class="hint">Diagram not available (data/workflow.svg missing).</p>'
    svg = svg[svg.find("<svg"):]  # drop XML declaration and doctype
    return f'<div class="workflow">{svg}</div><p class="hint">Source: docs/workflow.dot (same content as docs/workflow.puml).</p>'


def _run_steps(data: dict, prisma: dict | None) -> str:
    from .bibliography import match_counts

    models = (data.get("generator") or {}).get("models") or {}
    rows = []
    bib = (prisma or {}).get("bibliography")
    if bib and bib.get("matched") is not None and isinstance(bib["matched"], list):
        c = match_counts(bib)
        rows.append(("1 BibTeX matching", bib.get("model", ""),
                     f"{bib['pdfs_total']} PDFs: {c['export']} matched with an export entry, "
                     f"{c['generated_earlier'] + c['generated_now']} with a generated entry"
                     + (f", {c['copies']} identical copies ignored" if c["copies"] else "")
                     + (f"; {len(bib['unmatched_entries'])} export entries without PDF" if bib.get("unmatched_entries") else "")))
    if prisma:
        f = prisma["flow"]
        sc = f["screening"]
        rows.append(("2 Title/abstract screening", (prisma.get("selection_process") or {}).get("automation_tool", ""),
                     f"{sum(f['identification']['records_identified'].values())} records identified, "
                     f"{sc['records_screened']} screened ({sc.get('records_screened_on_bibtex_abstract', 0)} on the "
                     f"BibTeX abstract), {sc['records_excluded']['total']} excluded, "
                     f"{sc['reports_sought_for_retrieval']} included; {sc['reports_not_retrieved']} without PDF "
                     f"(to_retrieve.csv), {f['included']['studies']} go into the synthesis"
                     + (f"; raters 1 and 2 agreed on {ag['agreement_percent']} % (Cohen's κ {ag['cohens_kappa']}), "
                        + (f"rater 3 decided {ag['conflicts_to_rater3']} conflicts" if not ag.get("conflicts_without_rater3")
                           else f"{ag['conflicts_without_rater3']} conflicts counted as uncertain")
                        if (ag := sc.get("rater_agreement")) else "")))
    unverified = sum(1 for row in data["matrix"] for c in row["cells"].values() if c
                     for q in c["quotes"] if not q.get("verified"))
    quotes = sum(len(c["quotes"]) for row in data["matrix"] for c in row["cells"].values() if c)
    syn_models = ", ".join(f"{r}: {models[r]}" for r in ("describe", "themes", "cells", "conversation") if r in models)
    rows.append(("3 Synthesis on the full texts", syn_models,
                 f"{len(data['themes'])} themes × {len(data['sources'])} sources, {quotes} quotes "
                 f"({unverified} not found verbatim, after the revision)"))
    rv = data.get("review")
    if rv:
        sm = rv["summary"]
        rows.append(("4 Review and revision", f"review: {rv['review_model']}, revise: {rv['revise_model']}",
                     f"{sm['findings']} findings ({sm['evidence_verified']} with evidence found verbatim in the PDF); "
                     f"{sm['accepted']} accepted, {sm['rejected']} rejected; {sm['cells_changed']} cells and "
                     f"{sm['syntheses_changed']} syntheses revised"))
    else:
        rows.append(("4 Review and revision", "", "not run (--no-review or [reading] review = false)"))
    body = "".join(f"<tr><td>{esc(a)}</td><td>{esc(b)}</td><td>{esc(c)}</td></tr>" for a, b, c in rows)
    return f'<table class="steps"><thead><tr><th>Step</th><th>Model</th><th>Result</th></tr></thead><tbody>{body}</tbody></table>'


MATRIX_TOOLBAR = """<div class="toolbar">
  <input type="search" id="filter" placeholder="Search notes, quotes, sources …">
  <label><input type="checkbox" id="onlyHits"> only sources with hits in visible rows</label>
  <label><input type="checkbox" id="onlyUnverified"> highlight unverified quotes only</label>
  <span class="legend"><span style="background:var(--hit)"></span>addresses the theme
    <span style="background:transparent;border:1px solid var(--line)"></span>does not address it</span>
</div>"""

CSS = r"""
  .toolbar { display: flex; gap: 16px; align-items: center; margin: 8px 0 12px; flex-wrap: wrap; font-size: .88em; }
  .toolbar label { display: flex; gap: 6px; align-items: center; cursor: pointer; }
  .toolbar input[type=search] { padding: 5px 9px; border: 1px solid var(--line); border-radius: 6px; font: inherit;
       background: var(--bg); color: var(--fg); min-width: 240px; }
  .legend span { display: inline-block; width: 12px; height: 12px; border-radius: 3px; vertical-align: -2px; margin: 0 4px 0 10px; }
  .grid { overflow-x: auto; border: 1px solid var(--line); }
  #matrix { border-collapse: separate; border-spacing: 0; font-size: .82em; }
  #matrix th, #matrix td { border-right: 1px solid var(--line); border-bottom: 1px solid var(--line); }
  #matrix thead th { background: var(--head); font-weight: 600; padding: 8px 6px; vertical-align: bottom;
             min-width: 112px; max-width: 112px; text-align: left; cursor: pointer; }
  #matrix thead th .sid { color: var(--muted); font-weight: 400; display: block; }
  #matrix thead th.corner { position: sticky; left: 0; z-index: 2; min-width: 210px; max-width: 210px; cursor: default; }
  #matrix tbody th { position: sticky; left: 0; background: var(--head); z-index: 1; text-align: left; padding: 10px;
             min-width: 210px; max-width: 210px; vertical-align: top; cursor: pointer; }
  #matrix tbody th .label { font-weight: 600; display: block; }
  #matrix tbody th .cov { color: var(--muted); font-size: .9em; font-weight: 400; }
  #matrix td { padding: 6px; vertical-align: top; min-width: 112px; max-width: 112px; height: 74px; }
  #matrix td.hit { background: var(--hit); cursor: pointer; }
  #matrix td.hit:hover { background: var(--hit-strong); }
  #matrix td.empty { color: var(--muted); text-align: center; vertical-align: middle; }
  #matrix td .q { font-weight: 600; color: var(--accent); display: block; margin-bottom: 2px; }
  #matrix td .q.warn { color: var(--warn); }
  #matrix td .snip { display: -webkit-box; -webkit-line-clamp: 3; -webkit-box-orient: vertical; overflow: hidden; }
  #matrix .selected { outline: 2px solid var(--accent); outline-offset: -2px; }
  #matrix .dim { opacity: .18; }
  .book-content h5 { font-size: .78em; text-transform: uppercase; letter-spacing: .05em; color: var(--muted); margin: 18px 0 6px; }
  .book-content h6 { font-size: 1em; margin: 0 0 4px; }
  .theme, .book-content p, .cell-block, .source-block { max-width: 1050px; }
  .cols { display: grid; grid-template-columns: repeat(auto-fit, minmax(280px, 1fr)); gap: 0 28px; max-width: 1050px; }
  .cell-block { border-left: 2px solid var(--line); padding: 4px 0 4px 14px; margin: 12px 0; }
  .source-block { border-top: 1px solid var(--line); padding-top: 14px; margin-top: 16px; }
  .ids { color: var(--muted); font-size: .85em; font-weight: 400; }
  .quote { border-left: 3px solid var(--accent); padding: 4px 10px; margin: 10px 0; }
  .quote.unverified { border-color: var(--warn); background: var(--warn-bg); }
  .quote .src { font-size: .85em; margin-top: 4px; color: var(--muted); }
  .badge { font-size: .78em; padding: 1px 6px; border-radius: 9px; border: 1px solid currentColor; margin-left: 6px; }
  .badge.ok { color: var(--accent); } .badge.no { color: var(--warn); }
  .tags { display: flex; flex-wrap: wrap; gap: 5px; }
  .tags span { font-size: .82em; background: var(--head); border: 1px solid var(--line); border-radius: 10px; padding: 1px 8px; }
  ul { padding-left: 18px; margin: 6px 0; } li { margin: 4px 0; }
  table.steps { border-collapse: collapse; max-width: 1050px; font-size: .9em; }
  table.steps th, table.steps td { text-align: left; vertical-align: top; padding: 7px 10px; border-bottom: 1px solid var(--line); }
  table.steps th { background: var(--head); }
  .workflow { background: #fff; border: 1px solid var(--line); border-radius: 6px; padding: 12px; max-width: 760px; }
  .workflow svg { width: 100%; height: auto; }
  .finding { border-left: 3px solid var(--phase-head); padding: 4px 0 4px 12px; margin: 10px 0; max-width: 1050px; }
  .finding p { margin: 4px 0; }
  dl.run { display: grid; grid-template-columns: 190px 1fr; gap: 4px 14px; max-width: 1050px; }
  dl.run dt { color: var(--muted); } dl.run dd { margin: 0; }
"""

SCRIPT = r"""
(function () {
const data = __PAYLOAD__.data;
const sources = data.sources, themes = data.themes;
const rowById = Object.fromEntries(data.matrix.map(r => [r.theme_id, r]));
const esc = s => String(s ?? '').replace(/[&<>"]/g, c => ({'&':'&amp;','<':'&lt;','>':'&gt;','"':'&quot;'}[c]));
const cellText = c => c ? (c.notes + ' ' + c.quotes.map(q => q.text).join(' ')) : '';

function render() {
  const term = document.getElementById('filter').value.trim().toLowerCase();
  const onlyHits = document.getElementById('onlyHits').checked;
  const onlyUnv = document.getElementById('onlyUnverified').checked;
  const visible = sources.filter(s => !onlyHits || themes.some(t => rowById[t.id].cells[s.id]));
  let h = '<thead><tr><th class="corner">Theme \\ Source</th>';
  for (const s of visible) {
    h += `<th data-src="${s.id}" title="${esc(s.title || s.file)}">${esc(s.column_label)}<span class="sid">${s.id}${s.year ? ' · ' + esc(s.year) : ''}</span></th>`;
  }
  h += '</tr></thead><tbody>';
  for (const t of themes) {
    const row = rowById[t.id];
    const n = Object.values(row.cells).filter(Boolean).length;
    h += `<tr><th data-theme="${t.id}"><span class="label">${t.id} · ${esc(t.label)}</span><span class="cov">${n} of ${sources.length} sources</span></th>`;
    for (const s of visible) {
      const c = row.cells[s.id];
      if (!c) { h += '<td class="empty">–</td>'; continue; }
      const unv = c.quotes.filter(q => !q.verified).length;
      const match = !term || cellText(c).toLowerCase().includes(term) ||
                    (s.column_label + ' ' + (s.title || '') + ' ' + (s.bibtex_key || '')).toLowerCase().includes(term);
      const dim = (!match || (onlyUnv && !unv)) ? ' dim' : '';
      const ql = c.quotes.length + (c.quotes.length === 1 ? ' quote' : ' quotes') + (unv ? ` (${unv} unverified)` : '');
      h += `<td class="hit${dim}" data-theme="${t.id}" data-src="${s.id}"><span class="q${unv ? ' warn' : ''}">${ql}</span><span class="snip">${esc(c.notes)}</span></td>`;
    }
    h += '</tr>';
  }
  document.getElementById('matrix').innerHTML = h + '</tbody>';
}

function jump(id) {
  const el = document.getElementById(id);
  if (!el) return;
  document.querySelectorAll('.flash').forEach(e => e.classList.remove('flash'));
  el.classList.add('flash');
  el.scrollIntoView({behavior: 'smooth', block: 'start'});
  history.replaceState(null, '', '#' + id);
}

document.getElementById('matrix').addEventListener('click', e => {
  const el = e.target.closest('td.hit, tbody th, thead th[data-src]');
  if (!el) return;
  document.querySelectorAll('#matrix .selected').forEach(x => x.classList.remove('selected'));
  el.classList.add('selected');
  if (el.tagName === 'TD') jump(`cell-${el.dataset.theme}-${el.dataset.src}`);
  else if (el.dataset.theme) jump(`theme-${el.dataset.theme}`);
  else jump(`src-${el.dataset.src}`);
});
['filter', 'onlyHits', 'onlyUnverified'].forEach(id => document.getElementById(id).addEventListener('input', render));
render();
})();
"""
