"""LaTeX version of a run, written next to synthesis_matrix.html.

synthesis_matrix.tex contains, in this order:
  1. Research question (prose)
  2. Information sources and search strategy (prose, as section 1.1 of the HTML view)
  3. Eligibility criteria (table, as section 1.3)
  4. PRISMA 2020 flow diagram (TikZ figure, as section 1.4)
  5. Results per theme: description, conversation between the sources, agreements, disagreements, gaps
     (prose; without the notes and quotes per source)
  6. Method disclosure (prose, as chapter "Run information")

The bibliography is included.bib of the run (all BibTeX entries of the project, written LaTeX-safe by
bibliography.write); BibTeX prints only the cited ones. References in the LLM texts such as
"Staples (S01)" or "(S01, S02)" become \\citet / \\citep with the BibTeX keys of the sources.

Compile: lualatex synthesis_matrix && bibtex synthesis_matrix && lualatex synthesis_matrix && lualatex synthesis_matrix
(pdflatex works as well).
"""

from __future__ import annotations

import json
import re
from pathlib import Path

from .bibliography import BIB_FILE, make_latex_safe, read_entries

TEX_FILE = "synthesis_matrix.tex"

_SPECIAL = {"\\": r"\textbackslash{}", "&": r"\&", "%": r"\%", "$": r"\$", "#": r"\#", "_": r"\_",
            "{": r"\{", "}": r"\}", "~": r"\textasciitilde{}", "^": r"\textasciicircum{}"}


def tex(s) -> str:
    """Text for LaTeX: special characters escaped, quotation marks kept."""
    return "".join(_SPECIAL.get(c, c) for c in str(s if s is not None else ""))


def _sentence(s: str) -> str:
    s = s.strip()
    return s if not s or s[-1] in ".!?" else s + "."


def _join(items: list[str]) -> str:
    items = [i for i in items if i]
    if len(items) <= 1:
        return "".join(items)
    return ", ".join(items[:-1]) + " and " + items[-1]


class Citer:
    """Source ids -> citation commands with the keys of included.bib."""

    def __init__(self, sources: list[dict], keys: set[str] | None = None) -> None:
        self.key: dict[str, str] = {}
        self.label: dict[str, str] = {}
        for s in sources:
            self.label[s["id"]] = s.get("column_label") or s["id"]
            k = s.get("bibtex_key")
            if k and (keys is None or k in keys):
                self.key[s["id"]] = k

    def cite(self, ids: list[str], textual: bool = False) -> str:
        keys = [self.key[i] for i in ids if i in self.key]
        missing = [tex(self.label.get(i, i)) for i in ids if i not in self.key]
        parts = []
        if keys:
            parts.append(("\\citet{" if textual else "\\citep{") + ",".join(keys) + "}")
        if missing:
            parts.append("(" + "; ".join(missing) + ")" if not textual else _join(missing))
        return " ".join(parts)

    def text(self, s: str) -> str:
        """LLM text with source references replaced by citations."""
        t = tex(s)
        # "Label (S01)" -> \citet{key}
        for sid, label in sorted(self.label.items(), key=lambda x: -len(x[1])):
            if sid in self.key:
                t = re.sub(re.escape(tex(label)) + r"\s*\(\s*" + sid + r"\s*\)", lambda m, sid=sid: self.cite([sid], True), t)
        # "Label, S01" (inside a parenthesis) -> \citealp{key}: "(Parodi & Steglich, S133; Klement, S142)"
        for sid, label in sorted(self.label.items(), key=lambda x: -len(x[1])):
            if sid in self.key:
                t = re.sub(re.escape(tex(label)) + r",\s*" + sid + r"\b", lambda m, sid=sid: "\\citealp{" + self.key[sid] + "}", t)
        # "(S01, S02 and S03)" -> \citep{k1,k2,k3}
        def group(m: re.Match) -> str:
            ids = re.findall(r"S\d+", m.group(1))
            return self.cite(ids) if all(i in self.label for i in ids) else m.group(0)
        t = re.sub(r"\(\s*((?:S\d+)(?:\s*(?:,|;|and|&|\\&)\s*S\d+)*)\s*\)", group, t)
        # remaining bare ids
        return re.sub(r"\b(S\d+)\b", lambda m: self.cite([m.group(1)], True) if m.group(1) in self.label else m.group(0), t)


def _search(searches: list[dict]) -> str:
    if not searches:
        return "No search is documented for this review; the records are the PDFs of the project folder.\n"
    out = []
    for x in searches:
        when = f" on {tex(x['searched_on'])}" if x.get("searched_on") else ""
        h = f"We searched {tex(x['source'])}{when}"
        if x.get("query"):
            h += " with the following query:\n\\begin{quote}\\small\\ttfamily\\raggedright\n" + tex(x["query"].strip()) + "\n\\end{quote}\n"
        else:
            h += ". "
        period = ""
        if x.get("date_from") and x.get("date_to"):
            period = f"from {tex(x['date_from'])} to {tex(x['date_to'])}"
        elif x.get("date_from"):
            period = f"from {tex(x['date_from'])} on"
        elif x.get("date_to"):
            period = f"until {tex(x['date_to'])}"
        sent = []
        if period:
            sent.append(f"The search covered publications {period}.")
        if x.get("filters"):
            sent.append("Filters: " + "; ".join(tex(f) for f in x["filters"]) + ".")
        if x.get("hits") is not None:
            sent.append(f"It returned {x['hits']} hits.")
        if x.get("bibtex"):
            sent.append("We exported the records as BibTeX (" + ", ".join(tex(b) for b in x["bibtex"])
                        + ") and screened them on title and abstract of the exported entries.")
        if x.get("not_retrieved"):
            reason = f" ({tex(x['not_retrieved_reason'])})" if x.get("not_retrieved_reason") else ""
            sent.append(f"{x['not_retrieved']} full texts were not available{reason}.")
        if x.get("notes"):
            sent.append(_sentence(tex(x["notes"])))
        out.append(h + " ".join(sent))
    return "\n\n".join(out) + "\n"


def _criteria(prisma: dict) -> str:
    crit = prisma.get("eligibility_criteria") or {}
    rows = [(f"I{i}", "Inclusion", c) for i, c in enumerate(crit.get("inclusion") or [], 1)]
    rows += [(c["id"], "Exclusion", c["text"]) for c in crit.get("exclusion") or []]
    body = "\n".join(f"{tex(a)} & {b} & {tex(c)} \\\\" for a, b, c in rows)
    policy = "included" if crit.get("uncertain_policy") == "include" else "excluded"
    sel = prisma.get("selection_process") or {}
    return (
        "\\begin{table}[ht]\n\\centering\\small\n"
        "\\caption{Eligibility criteria}\\label{tab:criteria}\n"
        "\\begin{tabularx}{\\textwidth}{@{}l l X@{}}\n\\toprule\nID & Type & Criterion \\\\\n\\midrule\n"
        f"{body}\n\\bottomrule\n\\end{{tabularx}}\n\\end{{table}}\n\n"
        + _selection(prisma, policy)
        + (f"Basis of the decision: {_sentence(tex(sel['basis']))}" if sel.get("basis") else "") + "\n"
    )


def _selection(prisma: dict, policy: str) -> str:
    """Selection process as running text: one model, or two raters with a third for conflicts."""
    sel = prisma.get("selection_process") or {}
    raters = sel.get("raters") or []
    if len(raters) < 2:
        return (f"A language model ({tex(sel.get('automation_tool', ''))}) assessed each record once on title and "
                "abstract against the research question, the themes and the criteria in Table~\\ref{tab:criteria}. "
                f"Records whose assessment remained uncertain were {policy}. Manual decisions took precedence over "
                "the decision of the model. ")
    r = {x["rater"]: tex(x["model"]) for x in raters}
    text = (f"Two language models assessed each record independently on title and abstract against the research "
            f"question, the themes and the criteria in Table~\\ref{{tab:criteria}}: {r[1]} (rater~1) and {r[2]} "
            "(rater~2), with the same prompt. A record was included if both raters included it and excluded if "
            "both excluded it. ")
    if 3 in r:
        text += (f"In all other cases (disagreement, or an uncertain assessment by one rater) a third model, {r[3]}, "
                 f"decided. Records that the third rater assessed as uncertain were {policy}. ")
    else:
        text += f"The authors decided the records on which the raters did not agree; records not decided were {policy}. "
    ag = ((prisma.get("flow") or {}).get("screening") or {}).get("rater_agreement")
    if ag and ag.get("records_rated_by_both"):
        text += (f"Raters~1 and~2 agreed on {ag['agreements']} of {ag['records_rated_by_both']} records "
                 f"({ag['agreement_percent']}\\,\\%, Cohen's $\\kappa = {ag['cohens_kappa']}$"
                 + (f", PABAK $= {ag['pabak']}$" if ag.get("pabak") is not None else "") + "); "
                 + (f"rater~3 decided {ag['conflicts_to_rater3']} conflicts ({ag['rater3_include']} included, "
                    f"{ag['rater3_exclude']} excluded, {ag['rater3_uncertain']} uncertain). " if 3 in r else
                    (f"the authors decided {ag['conflicts_resolved_manually']} of the "
                     f"{ag['conflicts_without_rater3']} records with disagreement; " if ag.get("conflicts_resolved_manually")
                     else "") +
                    f"{ag['conflicts_without_rater3'] - ag.get('conflicts_resolved_manually', 0)} records with "
                    f"disagreement{' that remained' if ag.get('conflicts_resolved_manually') else ''} were {policy}. "))
    return text + "Manual decisions took precedence over the decisions of the models. "


def _box(title: str, lines: list[str], note: str = "") -> str:
    h = "\\textbf{" + tex(title) + "}"
    for ln in lines:
        h += "\\\\ " + ln
    if note:
        h += "\\\\ {\\footnotesize\\itshape " + note + "}"
    return h


def _flow(prisma: dict) -> str:
    f = prisma["flow"]
    ident, sc, inc = f["identification"], f["screening"], f["included"]
    rem = ident["records_removed_before_screening"]
    idl = [f"{tex(k if k != 'project_pdf_folder' else 'PDF folder of the project')} (n = {v})"
           for k, v in ident["records_identified"].items()]
    rml = [f"Duplicate records removed (n = {rem['duplicates']})"]
    rml += [f"\\quad {tex(k)} (n = {v})" for k, v in (rem.get("duplicates_detail") or {}).items()]
    rml += [f"Records marked as ineligible by automation tools (n = {rem.get('marked_ineligible_by_automation', 0)})",
            f"Records removed for other reasons (n = {rem['other_reasons']})"]
    rml += [f"\\quad {tex(k)} (n = {v})" for k, v in (rem.get("other_reasons_detail") or {}).items()]
    exc = sc["records_excluded"]
    exl = [f"(n = {exc['total']})", f"\\quad by automation tool (LLM) (n = {exc.get('by_automation', 0)})",
           f"\\quad by a human (n = {exc.get('by_human', 0)})"]
    exl += [f"\\quad {tex(k)} (n = {v})" for k, v in (exc.get("by_reason") or {}).items()]
    scl = [f"(n = {sc['records_screened']})"]
    if sc.get("records_screened_on_bibtex_abstract"):
        scl.append(f"\\quad on the abstract of the BibTeX entry (n = {sc['records_screened_on_bibtex_abstract']})")
    rex = sc.get("reports_excluded") or {}
    nodes = {
        "id": _box("Records identified from:", idl),
        "rm": _box("Records removed before screening:", rml),
        "sc": _box("Records screened", scl),
        "ex": _box("Records excluded", exl),
        "so": _box("Reports sought for retrieval", [f"(n = {sc['reports_sought_for_retrieval']})"]),
        "nr": _box("Reports not retrieved", [f"(n = {sc['reports_not_retrieved']})"],
                   "Included records without a full text." if sc["reports_not_retrieved"] else ""),
        "as": _box("Reports assessed for eligibility", [f"(n = {sc['reports_assessed_for_eligibility']})"]),
        "rx": _box("Reports excluded", [f"(n = {rex.get('total', 0)})"], tex(rex.get("note", ""))),
        "in": _box("Studies included in review", [f"(n = {inc['studies']})"]),
    }
    note = ident.get("consistency_note")
    return (
        "\\begin{figure}[!htbp]\n\\centering\n\\begin{tikzpicture}[\n"
        "  box/.style={draw, thick, align=left, text width=6.4cm, inner sep=5pt, font=\\footnotesize},\n"
        "  arr/.style={-{Latex[length=2.2mm]}, thick},\n  node distance=7mm and 9mm]\n"
        f"\\node[box] (id) {{{nodes['id']}}};\n"
        f"\\node[box, right=of id] (rm) {{{nodes['rm']}}};\n"
        f"\\node[box, below=of id] (sc) {{{nodes['sc']}}};\n"
        f"\\node[box, right=of sc] (ex) {{{nodes['ex']}}};\n"
        f"\\node[box, below=of sc] (so) {{{nodes['so']}}};\n"
        f"\\node[box, right=of so] (nr) {{{nodes['nr']}}};\n"
        f"\\node[box, below=of so] (as) {{{nodes['as']}}};\n"
        f"\\node[box, right=of as] (rx) {{{nodes['rx']}}};\n"
        f"\\node[box, below=of as] (in) {{{nodes['in']}}};\n"
        "\\draw[arr] (id) -- (rm); \\draw[arr] (id) -- (sc); \\draw[arr] (sc) -- (ex); \\draw[arr] (sc) -- (so);\n"
        "\\draw[arr] (so) -- (nr); \\draw[arr] (so) -- (as); \\draw[arr] (as) -- (rx); \\draw[arr] (as) -- (in);\n"
        "\\end{tikzpicture}\n"
        "\\caption{PRISMA 2020 flow diagram (Page et al., 2021, BMJ 372:n71)"
        + (f". Note: {tex(note)}" if note else "") + "}\\label{fig:prisma}\n\\end{figure}\n"
    )


def _points(items: list[dict], cite: Citer) -> str:
    return " ".join(_sentence(cite.text(p["point"])).rstrip(".") + (" " + cite.cite(p.get("source_ids") or []) if p.get("source_ids") else "") + "."
                    for p in items)


def _themes(data: dict, cite: Citer) -> str:
    rows = {r["theme_id"]: r for r in data["matrix"]}
    out = []
    for t in data["themes"]:
        row = rows[t["id"]]
        n = sum(1 for c in row["cells"].values() if c)
        h = f"\\subsection{{{tex(t['label'])}}}\\label{{theme:{t['id']}}}\n"
        h += f"{_sentence(tex(t.get('description', '')))} {n} of {len(data['sources'])} sources address this theme.\n\n"
        conv = row.get("conversation")
        if conv:
            h += "\\paragraph{Conversation between the sources.} " + _sentence(cite.text(conv.get("synthesis", ""))) + "\n\n"
            if conv.get("agreements"):
                h += "\\paragraph{Agreements.} " + _points(conv["agreements"], cite) + "\n\n"
            if conv.get("disagreements"):
                h += "\\paragraph{Disagreements.} " + _points(conv["disagreements"], cite) + "\n\n"
            if conv.get("gaps"):
                h += "\\paragraph{Gaps.} " + " ".join(_sentence(cite.text(g)) for g in conv["gaps"]) + "\n\n"
        out.append(h)
    return "\n".join(out)


def _validation_sentence(pv: dict) -> str:
    """The pilot check of the screening against a human, as one or two sentences."""
    parts = [f"To validate the automated screening, one author screened a stratified random sample of {pv['n']} "
             f"records blind to the ratings ({pv['n_included_stratum']} of the records the automation included, "
             f"{pv['n_excluded_stratum']} of those it excluded; seed {pv['seed']})."]
    final = (pv.get("agreement") or {}).get("final") or {}
    if final.get("n"):
        parts.append(f"The final automated decision agreed with the human decision on {final['agreement_percent']}\\,\\% "
                     f"of the sample (Cohen's $\\kappa = {final['cohens_kappa']}$)")
        est = pv.get("estimate") or {}
        if est.get("recall") is not None:
            parts[-1] += (f"; weighted by stratum, the estimated sensitivity of the automated screening is "
                          f"{est['recall']}\\,\\% (estimated relevant records missed: {est['missed']})")
        parts[-1] += "."
    return " ".join(parts)


def _methods(data: dict, prisma: dict | None) -> str:
    gen = data.get("generator") or {}
    project = data.get("project") or {}
    s = []
    s.append(f"We produced the synthesis matrix with synthesis-grunge {tex(gen.get('version', ''))}"
             + (f" (project {tex(project.get('name', ''))}, run {tex(project.get('run', ''))})" if project else "")
             + (f" on {tex(data['generated_at'][:10])}" if data.get("generated_at") else "") + ".")
    if prisma and prisma.get("bibliography"):
        b = prisma["bibliography"]
        s.append(f"The language model {tex(b.get('model', ''))} read DOI and title of each PDF to match it with the "
                 "BibTeX entries; for PDFs without an entry it generated a best-guess entry, which we checked.")
    if prisma:
        raters = (prisma.get("selection_process") or {}).get("raters") or []
        if len(raters) >= 2:
            s.append("The models " + ", ".join(f"{tex(x['model'])} (rater~{x['rater']})" for x in raters)
                     + " screened the records on title and abstract; the agreement rule is described above.")
        else:
            s.append(f"The model {tex((prisma.get('selection_process') or {}).get('automation_tool', ''))} screened "
                     "the records on title and abstract.")
    roles = {"describe": "read the opening pages of each source (bibliographic data, citation, overview)",
             "themes": "determined the themes", "cells": "filled the cells of the matrix from the full texts",
             "conversation": "wrote the conversation between the sources per theme"}
    models = gen.get("models") or {}
    parts = [f"{tex(models[r])} {txt}" for r, txt in roles.items() if r in models]
    if parts:
        s.append("For the synthesis, " + _join(parts) + ".")
    settings = gen.get("settings") or {}
    if settings:
        s.append("Settings: " + "; ".join(f"{tex(k.replace('_', ' '))} {tex(v)}" for k, v in settings.items()) + ".")
    rv = data.get("review")
    if rv:
        sm = rv["summary"]
        s.append(f"A second model, {tex(rv['review_model'])}, then reviewed the matrix: for each source it compared "
                 "the cells and every statement of the theme syntheses that cites the source with the full text of "
                 f"the source and reported problems with evidence from the text. It reported {sm['findings']} findings "
                 f"({sm['evidence_verified']} with evidence found verbatim in the PDF). {tex(rv['revise_model'])} "
                 f"worked the findings into the matrix; it accepted {sm['accepted']} and rejected {sm['rejected']}, "
                 f"and revised {sm['cells_changed']} cells and {sm['syntheses_changed']} theme syntheses. "
                 "New quotes from the revision were kept only if they appear verbatim in the PDF.")
    quotes = [q for r in data["matrix"] for c in r["cells"].values() if c for q in c["quotes"]]
    unverified = sum(1 for q in quotes if not q.get("verified"))
    loose = sum(1 for q in quotes if q.get("match") in ("punctuation", "omission"))
    s.append(f"The tool checked every quote against the text of its PDF; {len(quotes) - unverified} of {len(quotes)} "
             "quotes were found"
             + (f" ({loose} of them with differences in punctuation or spacing only, or with every part of a quote "
                "with an omission found in order)" if loose else " verbatim")
             + (f", {unverified} were not and need checking." if unverified else "."))
    s.append("All decisions and texts of the language models are documented in the files of the run "
             "(prisma.json, synthesis\\_matrix.json, run.json); the authors checked them.")
    pr = gen.get("prompts") or {}
    if pr.get("set"):
        sp = ((prisma or {}).get("selection_process") or {}).get("prompts") or {}
        s.append("The prompts are archived with the run (prompts.json) and identified by SHA-256 fingerprints: "
                 f"synthesis prompt set \\texttt{{{tex(pr['set'])}}}"
                 + (f", screening prompt set \\texttt{{{tex(sp['set'])}}}" if sp.get("set") else "")
                 + ("; changed from the defaults of the tool: " + tex(", ".join(pr["changed"])) if pr.get("changed")
                    else "; all prompts are the defaults of the tool") + ".")
    pv = (prisma or {}).get("human_validation")
    if pv and pv.get("n"):
        s.append(_validation_sentence(pv))
    if gen.get("config_files"):
        s.append("Configuration: " + ", ".join("\\texttt{" + tex(Path(f).name) + "}" for f in gen["config_files"]) + ".")
    h = " ".join(s) + "\n"
    if data.get("warnings"):
        h += "\n\\paragraph{Warnings of this run.} " + " ".join(_sentence(tex(w)) for w in data["warnings"]) + "\n"
    return h


def render_latex(data: dict, prisma: dict | None, keys: set[str] | None = None) -> str:
    cite = Citer(data["sources"], keys)
    project = data.get("project") or {}
    title = "synthesis-grunge" + (f" -- {project.get('name', '')}" if project else "")
    rq = data.get("research_question") or ""
    themes = [t["label"] for t in data["themes"]]
    parts = [PREAMBLE.replace("__TITLE__", tex(title)).replace("__DATE__", tex((data.get("generated_at") or "")[:10]))]
    parts.append("\\section{Research question}\\label{sec:question}\n")
    if rq:
        parts.append(f"This review addresses the research question: ``{tex(rq.strip())}''. ")
    parts.append(f"The synthesis is organised in {len(themes)} themes: "
                 + "; ".join(f"({i}) {tex(t)}" for i, t in enumerate(themes, 1)) + ".\n")
    if prisma:
        parts.append("\n\\section{Information sources and search strategy}\\label{sec:search}\n")
        parts.append(_search(prisma.get("information_sources") or []))
        parts.append("\n\\section{Eligibility criteria and selection process}\\label{sec:criteria}\n")
        parts.append(_criteria(prisma))
        parts.append("\n\\section{Selection of sources}\\label{sec:prisma}\n")
        f = prisma["flow"]
        parts.append(f"Figure~\\ref{{fig:prisma}} shows the selection of sources. Of "
                     f"{sum(f['identification']['records_identified'].values())} identified records, we screened "
                     f"{f['screening']['records_screened']} and included {f['included']['studies']} studies in the synthesis.\n\n")
        parts.append(_flow(prisma))
    parts.append(f"\n\\section{{Results by theme}}\\label{{sec:themes}}\n"
                 f"The synthesis draws on {len(data['sources'])} sources.\n\n")
    parts.append(_themes(data, cite))
    parts.append("\n\\section{Method disclosure}\\label{sec:methods}\n")
    parts.append(_methods(data, prisma))
    parts.append("\n\\bibliographystyle{plainnat}\n\\bibliography{" + BIB_FILE[:-4] + "}\n\\end{document}\n")
    return "".join(parts)


PREAMBLE = r"""% Generated by synthesis-grunge. Compile:
%   lualatex synthesis_matrix && bibtex synthesis_matrix && lualatex synthesis_matrix && lualatex synthesis_matrix
\documentclass[11pt,a4paper]{article}
\usepackage{iftex}
\ifPDFTeX
  \usepackage[utf8]{inputenc}
  \usepackage[T1]{fontenc}
  \usepackage{lmodern}
\else
  \usepackage{fontspec}
\fi
\usepackage[a4paper,margin=2.3cm]{geometry}
\usepackage{booktabs,tabularx}
\usepackage{tikz}
\usetikzlibrary{positioning,arrows.meta}
\usepackage[authoryear,round]{natbib}
\usepackage[hidelinks]{hyperref}
\setlength{\parskip}{0.4em}
\title{__TITLE__}
\date{__DATE__}
\begin{document}
\maketitle

"""


def write_latex(matrix_file: Path, out: Path | None = None) -> Path:
    data = json.loads(matrix_file.read_text(encoding="utf-8"))
    run = matrix_file.parent
    prisma_file = run / "prisma.json"
    prisma = json.loads(prisma_file.read_text(encoding="utf-8")) if prisma_file.is_file() else None
    keys = None
    if (run / BIB_FILE).is_file():
        make_latex_safe(run / BIB_FILE)
        found, _ = read_entries([run / BIB_FILE])
        keys = {x["entry"]["ID"] for x in found}
    out = out or run / TEX_FILE
    out.write_text(render_latex(data, prisma, keys), encoding="utf-8")
    return out
