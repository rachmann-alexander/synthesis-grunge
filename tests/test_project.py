"""Project folders: creation, project.toml layer, runs, separation of projects, BibTeX matching."""

from __future__ import annotations

import json
from datetime import datetime
from pathlib import Path

import pytest

from synthesis_grunge import cli
from synthesis_grunge.config import CONFIG_FILENAME, ConfigError, load_config
from synthesis_grunge.project import (ProjectError, init_project, list_projects, new_run_dir,
                                      require_project, resolve_project)
from test_pipeline import DOCS, FakeLLM, make_pdf

ROLES = ("bibmatch", "screening", "screening2", "screening3", "describe", "themes", "cells", "conversation")


def test_resolve_project_name_and_path(tmp_path: Path):
    assert resolve_project("demo", "projects") == Path("projects/demo")
    assert resolve_project("other/demo", "projects") == Path("other/demo")
    assert resolve_project(str(tmp_path), "projects") == tmp_path


def test_init_project_creates_structure_and_refuses_twice(tmp_path: Path):
    p = init_project(tmp_path / "projects" / "demo")
    assert (p / "project.toml").is_file() and (p / "pdfs").is_dir() and (p / "runs").is_dir()
    with pytest.raises(ProjectError, match="already exists"):
        init_project(p)
    with pytest.raises(ProjectError, match="new"):
        require_project(tmp_path / "projects" / "missing")


def test_run_dirs_are_unique_and_named_runs_reused(tmp_path: Path):
    now = datetime(2026, 12, 1, 19, 5)
    a = new_run_dir(tmp_path, now=now)
    b = new_run_dir(tmp_path, now=now)
    assert (a.name, b.name) == ("2026-12-01_1905", "2026-12-01_1905_2")
    assert new_run_dir(tmp_path, "test") == new_run_dir(tmp_path, "test")


def test_project_toml_overrides_global(tmp_path: Path):
    (tmp_path / CONFIG_FILENAME).write_text(
        '[synthesis]\nlanguage = "English"\nn_themes = 4\n[models]\ncells = "openai:global"\n', encoding="utf-8")
    p = init_project(tmp_path / "projects" / "demo")
    (p / "project.toml").write_text(
        '[project]\ndescription = "Demo"\n[synthesis]\nresearch_question = "Why?"\nthemes = ["A"]\n'
        '[models]\ncells = "anthropic:project"\n', encoding="utf-8")
    cfg = load_config(cwd=tmp_path, env={}, dotenv=False, project=p)
    assert cfg.synthesis.language == "English"  # global
    assert cfg.synthesis.n_themes == 4
    assert cfg.synthesis.research_question == "Why?"  # project
    assert cfg.synthesis.themes == ["A"]
    assert cfg.model_ref("cells") == "anthropic:project"
    assert cfg.model_origin["cells"] == "demo/project.toml"
    assert cfg.project.description == "Demo"
    assert len(cfg.sources) == 2

    # other projects do not see any of this
    q = init_project(tmp_path / "projects" / "other")
    cfg2 = load_config(cwd=tmp_path, env={}, dotenv=False, project=q)
    assert cfg2.synthesis.research_question == "" and cfg2.model_ref("cells") == "openai:global"


def test_project_toml_may_not_define_providers_or_run(tmp_path: Path):
    p = init_project(tmp_path / "demo")
    (p / "project.toml").write_text('[providers.x]\ntype = "openai"\n', encoding="utf-8")
    with pytest.raises(ConfigError, match="not allowed"):
        load_config(cwd=tmp_path, env={}, dotenv=False, project=p)
    (p / "project.toml").write_text('[run]\nworkers = 1\n', encoding="utf-8")
    with pytest.raises(ConfigError, match="not allowed"):
        load_config(cwd=tmp_path, env={}, dotenv=False, project=p)


def _fake_models(monkeypatch, **kw) -> FakeLLM:
    fake = FakeLLM(**kw)
    monkeypatch.setattr(cli, "build_models", lambda cfg: {r: fake for r in ROLES})
    return fake


def _fill(project: Path) -> None:
    for name, pages in DOCS.items():
        make_pdf(project / "pdfs" / name, pages)


def test_cli_full_project_workflow(tmp_path: Path, monkeypatch, capsys):
    monkeypatch.chdir(tmp_path)
    monkeypatch.setenv("ANTHROPIC_API_KEY", "a")
    _fake_models(monkeypatch)

    assert cli.main(["init"]) == 0
    assert cli.main(["new", "alpha"]) == 0
    assert cli.main(["new", "beta"]) == 0
    alpha = tmp_path / "projects" / "alpha"

    assert cli.main(["build", "alpha"]) == 2  # no PDFs yet
    assert "No PDFs" in capsys.readouterr().err

    _fill(alpha)
    (alpha / "project.toml").write_text('[project]\ndescription = "Test"\n[synthesis]\nthemes = ["Fear", "Coping"]\n',
                                        encoding="utf-8")
    assert cli.main(["build", "alpha", "--run", "first"]) == 0
    run = alpha / "runs" / "first"
    data = json.loads((run / "synthesis_matrix.json").read_text())
    log = json.loads((run / "run.json").read_text())
    assert [t["label"] for t in data["themes"]] == ["Fear", "Coping"]
    assert data["project"] == {"name": "alpha", "description": "Test", "run": "first"}
    assert any(f.endswith("project.toml") for f in data["generator"]["config_files"])
    assert log["pdfs"] == ["a_staples.pdf", "b_tiede.pdf"] and log["schema_errors"] == []

    # beta stays untouched
    beta = tmp_path / "projects" / "beta"
    assert list((beta / "runs").iterdir()) == []

    capsys.readouterr()
    assert cli.main(["list"]) == 0
    out = capsys.readouterr().out
    assert "alpha" in out and "2 themes x 2 sources" in out and "beta" in out

    assert cli.main(["models", "alpha"]) == 0
    assert cli.main(["build", "nosuchproject"]) == 2


def test_list_projects_without_folder(tmp_path: Path):
    assert list_projects(tmp_path / "nothing") == []


def test_show_writes_html_with_pdf_links(tmp_path: Path, monkeypatch, capsys):
    monkeypatch.chdir(tmp_path)
    _fake_models(monkeypatch)
    assert cli.main(["new", "alpha"]) == 0
    alpha = tmp_path / "projects" / "alpha"
    _fill(alpha)
    assert cli.main(["build", "alpha", "--run", "r1"]) == 0  # no question/themes: screening skipped
    assert "screening skipped" in capsys.readouterr().err
    html = (alpha / "runs" / "r1" / "synthesis_matrix.html").read_text()
    assert 'href="pdfs/a_staples.pdf' in html  # the run's own copy
    assert (alpha / "runs" / "r1" / "pdfs" / "a_staples.pdf").is_file()
    assert 'id="cell-T1-S01"' in html and 'id="theme-T2"' in html and 'id="src-S02"' in html  # everything is shown
    assert '<nav id="toc">' in html and 'href="#theme-T2"' in html and 'href="#sources"' in html
    assert "<title>synthesis-grunge – alpha / r1</title>" in html
    assert html.index('id="run"') < html.index('id="workflow"')  # the workflow is the last chapter
    assert "This run, step by step" in html and "<svg" in html and "3 Synthesis on the full texts" in html
    (alpha / "runs" / "r1" / "synthesis_matrix.html").unlink()
    assert cli.main(["show", "alpha"]) == 0
    assert (alpha / "runs" / "r1" / "synthesis_matrix.html").is_file()
    assert cli.main(["show", "alpha", "--run", "missing"]) == 2


def test_screening_excludes_and_synthesis_uses_only_included(tmp_path: Path, monkeypatch, capsys):
    monkeypatch.chdir(tmp_path)
    _fake_models(monkeypatch, exclude=("b_tiede.pdf",))
    assert cli.main(["new", "alpha"]) == 0
    alpha = tmp_path / "projects" / "alpha"
    _fill(alpha)
    (alpha / "pdfs" / "c_copy.pdf").write_bytes((alpha / "pdfs" / "a_staples.pdf").read_bytes())  # duplicate
    (alpha / "project.toml").write_text(
        '[synthesis]\nresearch_question = "How does fear work?"\nthemes = ["Fear", "Coping"]\n'
        '[screening]\nexclusion_criteria = ["Not about cities"]\n', encoding="utf-8")

    assert cli.main(["screen", "alpha"]) == 0
    rep = json.loads((alpha / "screening" / "screening.json").read_text())
    f = rep["flow"]
    # c_copy.pdf is the same file as a_staples.pdf: removed, but not counted as a record
    assert f["identification"]["records_identified"]["project_pdf_folder"] == 2
    assert f["identification"]["records_removed_before_screening"]["duplicates"] == 0
    assert f["identification"]["file_copies_ignored"] == 1
    rec = {r["file"]: r for r in rep["records"]}
    assert rec["c_copy.pdf"]["stage"] == "removed_duplicate" and rec["c_copy.pdf"]["file_copy"] is True
    assert f["screening"]["records_screened"] == 2
    assert f["screening"]["records_excluded"]["by_automation"] == 1
    assert list(f["screening"]["records_excluded"]["by_reason"]) == ["E1: Not about cities"]
    assert rep["included_files"] == ["a_staples.pdf"]
    assert rep["excluded_files"] == ["b_tiede.pdf", "c_copy.pdf"]
    assert rep["processed_files"] == ["a_staples.pdf", "b_tiede.pdf", "c_copy.pdf"]

    capsys.readouterr()
    assert cli.main(["build", "alpha", "--run", "r1"]) == 0
    run = alpha / "runs" / "r1"
    data = json.loads((run / "synthesis_matrix.json").read_text())
    assert [s["id"] for s in data["sources"]] == ["S01"]  # only included ones, stable ids
    assert data["screening"]["included"] == 1 and data["screening"]["excluded"] == 2
    assert (run / "prisma.json").is_file()
    assert not (run / "prisma.html").exists()  # part of synthesis_matrix.html
    flow_html = (run / "synthesis_matrix.html").read_text()
    assert "Literature search and screening (PRISMA 2020)" in flow_html and "Records screened" in flow_html
    assert flow_html.index('id="prisma"') < flow_html.index('id="synthesis"') < flow_html.index('id="run"')
    assert "<iframe" not in flow_html and "data-tab" not in flow_html
    assert 'href="#prisma-flow"' in flow_html and 'href="#theme-T1"' in flow_html  # table of contents
    assert 'href="../../pdfs/b_tiede.pdf"' in flow_html
    assert (alpha / "screening" / "screening.html").is_file()
    assert 'href="../pdfs/a_staples.pdf"' in (alpha / "screening" / "screening.html").read_text()
    assert "PRISMA flow diagram" in flow_html
    assert json.loads((run / "run.json").read_text())["synthesized_pdfs"] == ["a_staples.pdf"]
    # the run keeps its own copies of the synthesized PDFs; the links of the run point to them
    assert sorted(p.name for p in (run / "pdfs").iterdir()) == ["a_staples.pdf"]
    assert 'href="pdfs/a_staples.pdf' in flow_html
    assert "file = {pdfs/a_staples.pdf}" in (run / "included.bib").read_text().replace("file    ", "file ")

    # a manual decision beats the LLM
    (alpha / "project.toml").write_text(
        '[synthesis]\nthemes = ["Fear"]\n[screening]\ninclude_files = ["b_tiede.pdf"]\n', encoding="utf-8")
    assert cli.main(["build", "alpha", "--run", "r2"]) == 0
    data = json.loads((alpha / "runs" / "r2" / "synthesis_matrix.json").read_text())
    assert [s["id"] for s in data["sources"]] == ["S01", "S02"]
    rec = {r["file"]: r for r in json.loads((alpha / "runs" / "r2" / "prisma.json").read_text())["records"]}
    assert rec["b_tiede.pdf"]["decided_by"] == "human" and rec["b_tiede.pdf"]["llm_decision"] == "exclude"

    # --no-screening takes all
    assert cli.main(["build", "alpha", "--run", "r3", "--no-screening"]) == 0
    data = json.loads((alpha / "runs" / "r3" / "synthesis_matrix.json").read_text())
    assert len(data["sources"]) == 2 and "screening" not in data  # the copy is not read twice


def test_uncertain_policy(tmp_path: Path, monkeypatch):
    monkeypatch.chdir(tmp_path)
    _fake_models(monkeypatch, uncertain=("b_tiede.pdf",))
    assert cli.main(["new", "alpha"]) == 0
    alpha = tmp_path / "projects" / "alpha"
    _fill(alpha)
    (alpha / "project.toml").write_text('[synthesis]\nthemes = ["Fear"]\n[screening]\nuncertain = "exclude"\n',
                                        encoding="utf-8")
    assert cli.main(["screen", "alpha"]) == 0
    rep = json.loads((alpha / "screening" / "screening.json").read_text())
    assert rep["included_files"] == ["a_staples.pdf"] and rep["flow"]["screening"]["uncertain_records"] == 1
    (alpha / "project.toml").write_text('[synthesis]\nthemes = ["Fear"]\n[screening]\nuncertain = "maybe"\n',
                                        encoding="utf-8")
    assert cli.main(["screen", "alpha"]) == 2


SEARCH_TOML = """
[[search]]
source = "IEEE Xplore"
query = '''
(
"requirements engineering" OR "user stories"
)
AND
(
"domain knowledge" OR "tacit knowledge"
)
'''
date_from = "2016"
hits = 3
not_retrieved = 1
not_retrieved_reason = "Licence"

[synthesis]
themes = ["Fear"]
"""


def test_search_documented_in_prisma(tmp_path: Path, monkeypatch):
    monkeypatch.chdir(tmp_path)
    _fake_models(monkeypatch)
    assert cli.main(["new", "alpha"]) == 0
    alpha = tmp_path / "projects" / "alpha"
    _fill(alpha)
    (alpha / "project.toml").write_text(SEARCH_TOML, encoding="utf-8")
    assert cli.main(["screen", "alpha"]) == 0
    rep = json.loads((alpha / "screening" / "screening.json").read_text())
    src = rep["information_sources"][0]
    assert src["source"] == "IEEE Xplore" and src["date_from"] == "2016" and src["hits"] == 3
    assert '"domain knowledge" OR "tacit knowledge"' in src["query"]
    ident = rep["flow"]["identification"]
    assert ident["records_identified"] == {"IEEE Xplore": 3}
    assert ident["records_removed_before_screening"]["other_reasons"] == 1
    assert ident["records_removed_before_screening"]["other_reasons_detail"] == {"Licence (IEEE Xplore)": 1}
    assert ident["consistency_note"] is None and rep["flow"]["screening"]["records_screened"] == 2
    page = (alpha / "screening" / "screening.html").read_text()
    assert "Information sources and search strategy" in page and "from 2016" in page
    assert "&quot;domain knowledge&quot; OR &quot;tacit knowledge&quot;" in page
    assert "IEEE Xplore (n = 3)" in page and "IEEE Xplore: the hits reported by the database" in page
    assert "Licence (IEEE Xplore) (n = 1)" in page and "Check:" not in page

    (alpha / "project.toml").write_text(SEARCH_TOML.replace("hits = 3", "hits = 10"), encoding="utf-8")
    assert cli.main(["screen", "alpha"]) == 0
    assert "Check:" in (alpha / "screening" / "screening.html").read_text()

    (alpha / "project.toml").write_text('[[search]]\nquery = "x"\n[synthesis]\nthemes = ["Fear"]\n', encoding="utf-8")
    assert cli.main(["screen", "alpha"]) == 2  # source missing
    (alpha / "project.toml").write_text('[[search]]\nsource = "A"\nperiod = "x"\n', encoding="utf-8")
    assert cli.main(["screen", "alpha"]) == 2  # unknown key


# ---------------------------------------------------------------- BibTeX

BIB_ONE = """@ARTICLE{staples86,
  author={Staples, Brent},
  title={Black Men and {Public} Space},
  journal={Harper's},
  year={1986},
  doi={10.1000/staples}}

@INPROCEEDINGS{missing1,
  author={Nobody, A.},
  title={A Paper Without PDF},
  booktitle={Somewhere},
  year={2020},
  doi={10.1000/nopdf}}
"""

BIB_TWO = """@ARTICLE{tiede90,
  author={Tiede, Tom},
  title={The Great Strike},
  journal={Some Journal},
  year={1990},
  doi={10.1000/other-doi}}

@ARTICLE{staples86dup,
  author={Staples, Brent},
  title={Black Men and Public Space},
  journal={Harper's},
  year={1986},
  doi={https://doi.org/10.1000/STAPLES}}
"""


def _bib_project(tmp_path: Path, monkeypatch, extra_pdf: bool = True) -> Path:
    monkeypatch.chdir(tmp_path)
    _fake_models(monkeypatch)
    assert cli.main(["new", "alpha"]) == 0
    alpha = tmp_path / "projects" / "alpha"
    _fill(alpha)
    if extra_pdf:  # a PDF that has no BibTeX entry
        make_pdf(alpha / "pdfs" / "z_orphan.pdf", ["An Unrelated Document. 2021.", "Nothing about fear here at all."])
    (alpha / "pdfs" / "export1.bib").write_text(BIB_ONE, encoding="utf-8")
    (alpha / "pdfs" / "export2.bib").write_text(BIB_TWO, encoding="utf-8")
    (alpha / "project.toml").write_text('[synthesis]\nthemes = ["Fear", "Coping"]\n', encoding="utf-8")
    return alpha


def test_bib_matching_merges_files_and_generates_missing_entries(tmp_path: Path, monkeypatch, capsys):
    alpha = _bib_project(tmp_path, monkeypatch)
    fake = cli.build_models(None)["bibmatch"]
    before = (alpha / "pdfs" / "export1.bib").read_text()
    assert cli.main(["bib", "alpha"]) == 0  # every PDF has an entry
    out = capsys.readouterr().out
    assert "2 matched with an export entry" in out and "1 with a new generated entry" in out
    assert "1 generated entries are unchecked" in out and "1 export entries without a PDF" in out

    rep = json.loads((alpha / "screening" / "bibliography.json").read_text())
    assert rep["bib_files"] == ["export1.bib", "export2.bib"]
    assert rep["entries_total"] == 3 and rep["duplicate_entries_removed"] == 1  # same DOI in two files
    matched = {m["file"]: (m["key"], m["method"]) for m in rep["matched"]}
    assert matched == {"a_staples.pdf": ("staples86", "doi"),  # DOI found in the PDF text
                       "b_tiede.pdf": ("tiede90", "title"),  # DOI differs, title matches
                       "z_orphan.pdf": ("doe2021guessed", "generated")}
    assert rep["unmatched_pdfs"] == [] and [e["key"] for e in rep["unmatched_entries"]] == ["missing1"]
    assert rep["generated"] == [{"file": "z_orphan.pdf", "key": "doe2021guessed",
                                 "title": "Guessed title of z_orphan.pdf", "needs_check": True, "new": True}]

    gen = (alpha / "generated.bib").read_text()
    assert "@article{doe2021guessed," in gen and "please check" in gen and "file = {pdfs/z_orphan.pdf}" in gen
    assert "author = {Doe, Jane and Roe, R.}" in gen and "journal = {Journal of Guesses}" in gen
    assert "10.9999/invented" not in gen and "publisher" not in gen  # DOI not in the PDF, null values dropped
    merged = (alpha / "screening" / "included.bib").read_text()
    assert "staples86," in merged and "tiede90," in merged and "missing1," in merged and "doe2021guessed," in merged
    assert "staples86dup" not in merged
    assert "file = {pdfs/a_staples.pdf}" in merged and "file = {pdfs/b_tiede.pdf}" in merged
    assert (alpha / "pdfs" / "export1.bib").read_text() == before  # input files stay untouched

    # second run: the generated entry is matched by its file field, nothing is generated again
    fake.generated.clear()
    assert cli.main(["bib", "alpha"]) == 0
    rep = json.loads((alpha / "screening" / "bibliography.json").read_text())
    assert fake.generated == [] and (alpha / "generated.bib").read_text() == gen
    assert {m["file"]: m["method"] for m in rep["matched"]}["z_orphan.pdf"] == "file"
    assert rep["generated"][0]["needs_check"] is True and rep["generated"][0]["new"] is False

    # after checking: the user corrects the entry and deletes the note
    checked = gen.replace("Guessed title of z_orphan.pdf", "An Unrelated Document")
    checked = "\n".join(line for line in checked.splitlines() if "please check" not in line)
    (alpha / "generated.bib").write_text(checked, encoding="utf-8")
    capsys.readouterr()
    assert cli.main(["bib", "alpha"]) == 0
    assert "unchecked" not in capsys.readouterr().out
    assert "An Unrelated Document" in (alpha / "screening" / "included.bib").read_text()


def test_build_with_bib_synthesises_matched_and_generated(tmp_path: Path, monkeypatch, capsys):
    alpha = _bib_project(tmp_path, monkeypatch)
    assert cli.main(["build", "alpha", "--run", "r1"]) == 0
    run = alpha / "runs" / "r1"
    data = json.loads((run / "synthesis_matrix.json").read_text())
    assert [(s["file"], s["bibtex_key"]) for s in data["sources"]] == [
        ("a_staples.pdf", "staples86"), ("b_tiede.pdf", "tiede90"), ("z_orphan.pdf", "doe2021guessed")]
    assert data["bibliography"]["generated"][0]["key"] == "doe2021guessed"
    assert data["bibliography"]["matched"] == 2 and data["bibliography"]["unmatched_pdfs"] == []
    assert data["bibliography"]["unmatched_entries"][0]["key"] == "missing1"
    assert (run / "included.bib").is_file() and (run / "bibliography.json").is_file()

    prisma = json.loads((run / "prisma.json").read_text())
    ident = prisma["flow"]["identification"]
    assert ident["records_identified"] == {"BibTeX: export1.bib, export2.bib": 4,  # 3 entries + 1 duplicate
                                           "Other sources (PDFs not in the BibTeX export; entry generated)": 1}
    removed = ident["records_removed_before_screening"]
    assert removed["duplicates"] == 1 and removed["other_reasons"] == 0 and ident["consistency_note"] is None
    sc = prisma["flow"]["screening"]
    assert sc["records_screened"] == 4  # 5 - 1 duplicate; the entry without PDF is screened too
    assert sc["reports_not_retrieved"] == 1 and prisma["flow"]["included"]["studies"] == 3
    stages = {(r.get("file") or r.get("bibtex_key")): r["stage"] for r in prisma["records"]}
    assert stages == {"a_staples.pdf": "included", "b_tiede.pdf": "included", "z_orphan.pdf": "included",
                      "missing1": "included"}
    assert prisma["included_entries_without_pdf"] == ["missing1"]
    rec = next(r for r in prisma["records"] if r.get("file") == "z_orphan.pdf")
    assert rec["bibtex_generated"] is True and rec["bibtex_needs_check"] is True

    html = (run / "synthesis_matrix.html").read_text()
    assert "Generated entries to check" in html and "doe2021guessed" in html and "generated – check" in html
    assert "BibTeX entries without a PDF" in html and "missing1" in html


PEDOCS_BIB = """@article{ Lernraum2024,
author = {Muster, Maria and Beispiel, Bert},
title = {Mobile Lernr{\\"a}ume an Hochschulen},
year = {2024},
journal = {Zeitschrift f{\\"u}r Hochschulentwicklung},
abstract = {Der Beitrag beschreibt einen Lernbus, der Studierende zu Exkursionen in die Stadt f{\\"u}hrt und dort transdisziplin{\\"a}re Projekte erm{\\"o}glicht. Gestaltungsprinzipien werden aus drei Fallstudien abgeleitet und diskutiert.},
doi = {https://doi.org/10.25656/01:1},
doi = {https://doi.org/10.1000/lernbus},
}

@article{ Ohne2023,
author = {Leer, Lea},
title = {Ein Beitrag ohne Abstract},
year = {2023},
journal = {Irgendwo},
}
"""

SCOPING_TOML = """
[[search]]
source = "Journal A"
hits = 3
not_retrieved = 1
not_retrieved_reason = "Download failed"

[[search]]
source = "peDOCS"
bibtex = "pedocs.bib"
hits = 2

[synthesis]
themes = ["Fear", "Coping"]
"""


def test_scoping_review_screens_on_bibtex_abstracts_synthesis_on_full_texts(tmp_path: Path, monkeypatch, capsys):
    monkeypatch.chdir(tmp_path)
    fake = _fake_models(monkeypatch)
    assert cli.main(["new", "alpha"]) == 0
    alpha = tmp_path / "projects" / "alpha"
    _fill(alpha)
    (alpha / "pdfs" / "pedocs.bib").write_text(PEDOCS_BIB, encoding="utf-8")
    (alpha / "project.toml").write_text(SCOPING_TOML, encoding="utf-8")
    assert cli.main(["build", "alpha", "--run", "r1"]) == 0
    assert "2 included records have no PDF yet" in capsys.readouterr().out

    screened = [c for c in fake.calls if c.startswith("Title/abstract screening")]
    assert len(screened) == 8  # (2 PDFs + 2 entries without PDF) x 2 raters
    assert any("Abstract: Der Beitrag beschreibt einen Lernbus" in c and "Title: Mobile Lernräume an Hochschulen" in c
               for c in screened)
    assert any("Abstract: (none in the BibTeX entry)" in c for c in screened)

    run = alpha / "runs" / "r1"
    prisma = json.loads((run / "prisma.json").read_text())
    ident = prisma["flow"]["identification"]
    assert ident["records_identified"] == {"Journal A": 3, "peDOCS": 2}
    assert ident["records_removed_before_screening"]["other_reasons_detail"] == {"Download failed (Journal A)": 1}
    assert ident["consistency_note"] is None
    sc = prisma["flow"]["screening"]
    assert sc["records_screened"] == 4 and sc["records_screened_on_bibtex_abstract"] == 1
    assert sc["reports_sought_for_retrieval"] == 4 and sc["reports_not_retrieved"] == 2
    assert prisma["flow"]["included"] == {"studies": 2, "reports": 2}
    rec = next(r for r in prisma["records"] if r.get("bibtex_key") == "Lernraum2024")
    assert rec["abstract_source"] == "bibtex" and rec["doi"] == "10.1000/lernbus"
    assert rec["authors"] == ["Muster, Maria", "Beispiel, Bert"]

    # the synthesis reads only full texts
    data = json.loads((run / "synthesis_matrix.json").read_text())
    assert [s["file"] for s in data["sources"]] == ["a_staples.pdf", "b_tiede.pdf"]
    todo = (alpha / "to_retrieve.csv").read_text(encoding="utf-8")
    assert todo.startswith("bibtex_key,authors,year,title,doi,url") and "Lernraum2024" in todo and "10.1000/lernbus" in todo
    assert "Ohne2023" in todo
    assert "see to_retrieve.csv" in (run / "synthesis_matrix.html").read_text()

    # LaTeX next to the HTML view: question, search, criteria table, PRISMA figure, themes, methods; no notes/quotes
    tex = (run / "synthesis_matrix.tex").read_text(encoding="utf-8")
    for part in ("\\section{Research question}", "\\section{Information sources and search strategy}",
                 "\\begin{tabularx}", "\\begin{tikzpicture}", "\\section{Results by theme}",
                 "\\paragraph{Conversation between the sources.}", "\\section{Method disclosure}",
                 "We searched peDOCS", "\\bibliography{included}"):
        assert part in tex, part
    assert "Notes and evidence" not in tex and "quote}" not in tex.split("\\section{Results by theme}")[1]
    assert not (run / "synthesis_matrix.bib").exists()
    bib = (run / "included.bib").read_text(encoding="utf-8")  # the bibliography of the LaTeX text
    assert "title = {{Mobile Lernräume an Hochschulen}}" in bib or "{Mobile Lernr" in bib

    # the PDF of an included entry arrives (twice, as a download copy): same screening prompt as before,
    # so the cached decision stays; the copy is ignored; the PDF goes into the synthesis
    first = [c for c in screened if "Lernraum2024" in c]
    pages = ["Mobile Lernräume an Hochschulen. Maria Muster, Bert Beispiel. doi:10.1000/lernbus",
             "Der Lernbus fährt Studierende zu Exkursionen in die Stadt. " * 20]
    make_pdf(alpha / "pdfs" / "Muster_2024.pdf", pages)
    (alpha / "pdfs" / "Muster_2024 (1).pdf").write_bytes((alpha / "pdfs" / "Muster_2024.pdf").read_bytes())
    fake.calls.clear()
    assert cli.main(["build", "alpha", "--run", "r2"]) == 0
    again = [c for c in fake.calls if c.startswith("Title/abstract screening") and "Lernraum2024" in c]
    assert again == first
    assert not any(c.startswith("Build a bibliographic") and "Muster_2024" in c for c in fake.calls)
    data = json.loads((alpha / "runs" / "r2" / "synthesis_matrix.json").read_text())
    keys = {s["file"]: s["bibtex_key"] for s in data["sources"]}
    assert len(keys) == 3 and keys["Muster_2024 (1).pdf"] == "Lernraum2024"  # first of the two copies in name order
    prisma = json.loads((alpha / "runs" / "r2" / "prisma.json").read_text())
    assert prisma["flow"]["identification"]["file_copies_ignored"] == 1
    assert prisma["flow"]["screening"]["records_screened"] == 4 and prisma["flow"]["screening"]["reports_not_retrieved"] == 1
    assert prisma["flow"]["identification"]["consistency_note"] is None


def test_bibtex_keys_with_spaces_and_repeated_keys_are_kept(tmp_path: Path):
    from synthesis_grunge import bibliography as bibl
    f = tmp_path / "x.bib"
    f.write_text("""@article{ Hoffmann2024,
title = {Erster Beitrag ueber Lernraeume an Hochschulen},
year = {2024},
doi = {https://doi.org/10.25656/01:1},
doi = {https://doi.org/10.1000/a},
}

@article{ Hoffmann2024,
title = {Zweiter Beitrag ueber etwas ganz anderes},
year = {2024},
doi = {https://doi.org/10.25656/01:2},
doi = {https://doi.org/10.1000/b},
}

@incollection{ Künzli David2021,
title = {Ein Beitrag mit Leerzeichen im Schluessel},
year = {2021},
}

@article{ Kopie2024,
title = {Erster Beitrag ueber Lernraeume an Hochschulen},
year = {2024},
}
""", encoding="utf-8")
    entries, dups = bibl.read_entries([f])
    assert [x["entry"]["ID"] for x in entries] == ["Hoffmann2024", "Hoffmann2024b", "KünzliDavid2021"]
    assert dups == 1  # same title and year as the first entry
    assert [x["entry"]["doi"] for x in entries[:2]] == ["10.1000/a", "10.1000/b"]
    assert entries[0]["entry"]["doi_alt"] == "10.25656/01:1"


def test_latex_citations_and_escaping():
    from synthesis_grunge.bibliography import for_latex
    from synthesis_grunge.latex_report import Citer, tex
    srcs = [{"id": "S01", "column_label": "Parodi & Steglich", "bibtex_key": "Parodi2021"},
            {"id": "S02", "column_label": "Klement", "bibtex_key": "Klement2025"},
            {"id": "S03", "column_label": "Fränkel et al.", "bibtex_key": "Fränkel2024b"}]
    c = Citer(srcs, {"Parodi2021", "Klement2025", "Fränkel2024b"})
    assert c.text("as Fränkel et al. (S03) show") == "as \\citet{Fränkel2024b} show"
    assert c.text("(Parodi & Steglich, S01; Klement, S02)") == "(\\citealp{Parodi2021}; \\citealp{Klement2025})"
    assert c.text("see (S01, S02)") == "see \\citep{Parodi2021,Klement2025}"
    assert c.text("100% of S02") == "100\\% of \\citet{Klement2025}"
    assert tex("a_b {c}") == "a\\_b \\{c\\}"
    e = for_latex({"ID": "x", "title": "T & U", "journal": "Haushalt in Bildung & Forschung",
                   "url": "https://a.b/c_d", "file": "pdfs/a_b.pdf"})
    assert e == {"ID": "x", "title": "{T \\& U}", "journal": "Haushalt in Bildung \\& Forschung",
                 "url": "https://a.b/c_d", "file": "pdfs/a_b.pdf"}


class Rater(FakeLLM):
    """FakeLLM with fixed screening decisions per file."""

    def __init__(self, name: str, decisions: dict[str, str]):
        super().__init__()
        self.name = name
        self.decisions = decisions
        self.screened: list[str] = []

    def complete(self, system: str, user: str) -> str:
        if user.startswith("Title/abstract screening"):
            import re

            fname = re.search(r"File name: (.+)", user).group(1).strip()
            self.screened.append(fname)
            d = self.decisions.get(fname, "include")
            return json.dumps({"title": f"Title of {fname}", "abstract": None, "authors": ["X"], "year": "1986",
                               "doi": None, "decision": d, "criterion": "E1" if d == "exclude" else None,
                               "reason": f"{self.name} says {d}", "relevant_themes": ["Fear"]})
        return super().complete(system, user)


def test_two_raters_and_a_third_for_conflicts(tmp_path: Path, monkeypatch, capsys):
    monkeypatch.chdir(tmp_path)
    base = FakeLLM()
    r1 = Rater("fake:r1", {"a_staples.pdf": "include", "b_tiede.pdf": "include", "c_extra.pdf": "exclude"})
    r2 = Rater("fake:r2", {"a_staples.pdf": "include", "b_tiede.pdf": "exclude", "c_extra.pdf": "exclude"})
    r3 = Rater("fake:r3", {"b_tiede.pdf": "exclude"})
    models = {r: base for r in ROLES}
    models.update(screening=r1, screening2=r2, screening3=r3)
    monkeypatch.setattr(cli, "build_models", lambda cfg: models)
    assert cli.main(["new", "alpha"]) == 0
    alpha = tmp_path / "projects" / "alpha"
    _fill(alpha)
    make_pdf(alpha / "pdfs" / "c_extra.pdf", ["A third text about something else entirely.", "Second page."])
    (alpha / "project.toml").write_text(
        '[synthesis]\nresearch_question = "How does fear work?"\nthemes = ["Fear"]\n'
        '[screening]\nexclusion_criteria = ["Not about cities"]\n', encoding="utf-8")

    assert cli.main(["screen", "alpha"]) == 0
    rep = json.loads((alpha / "screening" / "screening.json").read_text())
    rec = {r["file"]: r for r in rep["records"]}
    assert rec["a_staples.pdf"]["stage"] == "included" and rec["a_staples.pdf"]["consensus"] == "agreement"
    assert rec["c_extra.pdf"]["stage"] == "excluded" and rec["c_extra.pdf"]["consensus"] == "agreement"
    assert rec["b_tiede.pdf"]["stage"] == "excluded" and rec["b_tiede.pdf"]["consensus"] == "rater 3"
    assert [x["decision"] for x in rec["b_tiede.pdf"]["ratings"]] == ["include", "exclude", "exclude"]
    assert rec["b_tiede.pdf"]["reason"] == "fake:r3 says exclude"
    assert r3.screened == ["b_tiede.pdf"]  # rater 3 only sees the conflict
    ag = rep["flow"]["screening"]["rater_agreement"]
    assert ag["records_rated_by_both"] == 3 and ag["agreements"] == 2 and ag["conflicts_to_rater3"] == 1
    assert ag["cohens_kappa"] == 0.4  # po = 2/3, pe = 4/9
    assert [x["model"] for x in rep["selection_process"]["raters"]] == ["fake:r1", "fake:r2", "fake:r3"]
    html = (alpha / "screening" / "screening.html").read_text()
    assert "Agreement of raters 1 and 2" in html and "<th>Raters</th>" in html

    # rater 3 uncertain: the uncertain policy decides
    r3.decisions["b_tiede.pdf"] = "uncertain"
    assert cli.main(["screen", "alpha"]) == 0
    rec = {r["file"]: r for r in json.loads((alpha / "screening" / "screening.json").read_text())["records"]}
    assert rec["b_tiede.pdf"]["stage"] == "included" and rec["b_tiede.pdf"]["llm_decision"] == "uncertain"

    # raters = 1: only rater 1 decides
    (alpha / "project.toml").write_text(
        '[synthesis]\nthemes = ["Fear"]\n[screening]\nraters = 1\n', encoding="utf-8")
    n2 = len(r2.screened)
    assert cli.main(["build", "alpha", "--run", "single"]) == 0
    assert len(r2.screened) == n2
    prisma = json.loads((alpha / "runs" / "single" / "prisma.json").read_text())
    assert prisma["flow"]["screening"]["rater_agreement"] is None
    assert "ratings" not in prisma["records"][0]
    tex = (alpha / "runs" / "single" / "synthesis_matrix.tex").read_text()
    assert "A language model (fake:r1)" in tex


def test_two_raters_latex_text(tmp_path: Path, monkeypatch):
    from synthesis_grunge.latex_report import _selection

    prisma = {"selection_process": {"raters": [{"rater": 1, "model": "a"}, {"rater": 2, "model": "b"},
                                               {"rater": 3, "model": "c"}]},
              "flow": {"screening": {"rater_agreement": {
                  "records_rated_by_both": 10, "agreements": 8, "agreement_percent": 80.0, "cohens_kappa": 0.6,
                  "conflicts_to_rater3": 2, "rater3_include": 1, "rater3_exclude": 1, "rater3_uncertain": 0}}}}
    text = _selection(prisma, "included")
    assert "a (rater~1) and b (rater~2)" in text and "a third model, c, decided" in text
    assert "$\\kappa = 0.6$" in text


def test_two_raters_without_a_third(tmp_path: Path, monkeypatch, capsys):
    monkeypatch.chdir(tmp_path)
    base = FakeLLM()
    r1 = Rater("fake:r1", {"a_staples.pdf": "include", "b_tiede.pdf": "exclude"})
    r2 = Rater("fake:r2", {"a_staples.pdf": "exclude", "b_tiede.pdf": "exclude"})
    r3 = Rater("fake:r3", {})
    models = {r: base for r in ROLES}
    models.update(screening=r1, screening2=r2, screening3=r3)
    monkeypatch.setattr(cli, "build_models", lambda cfg: models)
    assert cli.main(["new", "alpha"]) == 0
    alpha = tmp_path / "projects" / "alpha"
    _fill(alpha)
    (alpha / "project.toml").write_text(
        '[synthesis]\nresearch_question = "How does fear work?"\nthemes = ["Fear"]\n'
        '[screening]\nexclusion_criteria = ["Not about cities"]\nthird_rater = false\n', encoding="utf-8")
    assert cli.main(["build", "alpha", "--run", "two"]) == 0
    out = capsys.readouterr().out
    assert r3.screened == []
    run = alpha / "runs" / "two"
    prisma = json.loads((run / "prisma.json").read_text())
    rec = {r["file"]: r for r in prisma["records"]}
    assert rec["a_staples.pdf"]["consensus"] == "conflict" and rec["a_staples.pdf"]["stage"] == "included"
    assert rec["b_tiede.pdf"]["stage"] == "excluded"
    assert len(prisma["selection_process"]["raters"]) == 2
    assert "1 conflicts: 0 decided by you, 1 open, counted as uncertain (included)" in out
    assert "PABAK" in out
    assert "1 conflicts (no third rater): 0 decided by a human reviewer, 1 counted as uncertain" in (
        run / "synthesis_matrix.html").read_text()
    tex = (run / "synthesis_matrix.tex").read_text()
    assert "records with disagreement were included" in tex and "third model" not in tex

    # the conflict goes to conflicts.csv; a human decision there wins in the next run
    import csv

    path = alpha / "screening" / "conflicts.csv"
    rows = list(csv.DictReader(path.open(encoding="utf-8-sig")))
    assert [(r["record"], r["open"], r["rater1"], r["rater2"]) for r in rows] == [
        (rec["a_staples.pdf"]["bibtex_key"] or "a_staples.pdf", "yes", "include", "exclude")]
    text = path.read_text(encoding="utf-8-sig").splitlines()
    head, line = text[0].split(","), text[1].split(",")
    line[head.index("decision")], line[head.index("criterion")], line[head.index("note")] = "aus", "E1", "only furniture"
    path.write_text(";".join(head) + "\n" + ";".join(line) + "\n", encoding="utf-8")  # as Excel (German) saves it
    assert cli.main(["screen", "alpha"]) == 0
    out = capsys.readouterr().out
    rec2 = {r["file"]: r for r in json.loads((alpha / "screening" / "screening.json").read_text())["records"]}
    a = rec2["a_staples.pdf"]
    assert (a["stage"], a["decided_by"], a["criterion"]) == ("excluded", "human", "E1")
    assert "resolved manually (conflicts file): only furniture" in a["reason"]
    assert "1 decided by you, 0 open" in out
    rows = list(csv.DictReader(path.open(encoding="utf-8-sig")))
    assert rows[0]["decision"] == "exclude" and rows[0]["open"] == ""  # kept, normalised

    # the same in Excel: conflicts.xlsx with drop-downs; a decision there wins over the CSV
    from openpyxl import load_workbook

    xlsx = alpha / "conflicts.xlsx"
    wb = load_workbook(xlsx)
    ws = wb["Conflicts"]
    assert [c.value for c in ws[1]][:4] == ["decision", "criterion", "note", "record"]
    assert ws["A2"].value == "exclude" and ws["B2"].value == "E1"
    assert {dv.formula1 for dv in ws.data_validations.dataValidation} == {'"include,exclude"', '"E0,E1"'}
    assert "How to" in wb.sheetnames
    ws["A2"], ws["B2"], ws["C2"] = "include", None, "mobile after all"
    wb.save(xlsx)
    assert cli.main(["screen", "alpha"]) == 0
    a = {r["file"]: r for r in json.loads((alpha / "screening" / "screening.json").read_text())["records"]}["a_staples.pdf"]
    assert (a["stage"], a["decided_by"]) == ("included", "human") and a["reason"].endswith("mobile after all")
    assert list(csv.DictReader(path.open(encoding="utf-8-sig")))[0]["decision"] == "include"  # CSV follows


def test_old_layout_is_moved(tmp_path: Path, monkeypatch):
    """Projects of the older layout (everything on top) move to screening/ and .cache/ on first use."""
    monkeypatch.chdir(tmp_path)
    assert cli.main(["new", "alpha"]) == 0
    alpha = tmp_path / "projects" / "alpha"
    for name in ("screening.json", "included.bib", "conflicts.csv", "pdf_ids.json"):
        (alpha / name).write_text("{}", encoding="utf-8")
    (alpha / "conflicts.xlsx").write_text("x", encoding="utf-8")
    from synthesis_grunge.project import require_project

    require_project(alpha)
    assert sorted(p.name for p in (alpha / "screening").iterdir()) == ["conflicts.csv", "included.bib", "screening.json"]
    assert (alpha / ".cache" / "pdf_ids.json").is_file() and (alpha / "conflicts.xlsx").is_file()
    assert not (alpha / "screening.json").exists()


def test_status_tells_the_next_step(tmp_path: Path, monkeypatch, capsys):
    monkeypatch.chdir(tmp_path)
    _fake_models(monkeypatch)
    assert cli.main(["new", "alpha"]) == 0
    alpha = tmp_path / "projects" / "alpha"
    capsys.readouterr()
    assert cli.main(["status", "alpha"]) == 0
    out = capsys.readouterr().out
    assert "You: add research question, themes, inclusion criteria" in out and "Screening  not run yet" in out
    _fill(alpha)
    (alpha / "project.toml").write_text(
        '[synthesis]\nresearch_question = "How does fear work?"\nthemes = ["Fear"]\n'
        '[screening]\ninclusion_criteria = ["About fear"]\nraters = 1\n', encoding="utf-8")
    assert cli.main(["status", "alpha", "--json"]) == 0
    st = json.loads(capsys.readouterr().out)
    assert st["next_steps"] == ["Run: uv run sgr screen alpha"]
    assert cli.main(["build", "alpha", "--run", "r1"]) == 0
    capsys.readouterr()
    assert cli.main(["status", "alpha", "--json"]) == 0
    st = json.loads(capsys.readouterr().out)
    assert st["latest_run"]["name"] == "r1" and st["screening"]["included"] >= 1
    assert not any(x.startswith("Run:") for x in st["next_steps"])


def test_pilot_check_against_a_human(tmp_path: Path, monkeypatch, capsys):
    monkeypatch.chdir(tmp_path)
    base = FakeLLM()
    r1 = Rater("fake:r1", {"a_staples.pdf": "include", "b_tiede.pdf": "exclude", "c_extra.pdf": "exclude"})
    r2 = Rater("fake:r2", {"a_staples.pdf": "include", "b_tiede.pdf": "exclude", "c_extra.pdf": "exclude"})
    models = {r: base for r in ROLES}
    models.update(screening=r1, screening2=r2, screening3=base)
    monkeypatch.setattr(cli, "build_models", lambda cfg: models)
    assert cli.main(["new", "alpha"]) == 0
    alpha = tmp_path / "projects" / "alpha"
    _fill(alpha)
    make_pdf(alpha / "pdfs" / "c_extra.pdf", ["A third text about something else entirely.", "Second page."])
    (alpha / "project.toml").write_text(
        '[synthesis]\nresearch_question = "How does fear work?"\nthemes = ["Fear"]\n'
        '[screening]\ninclusion_criteria = ["About fear"]\nthird_rater = false\n', encoding="utf-8")
    assert cli.main(["pilot", "alpha"]) == 1  # no screening yet
    assert cli.main(["screen", "alpha"]) == 0
    capsys.readouterr()

    assert cli.main(["pilot", "alpha", "--included", "5", "--excluded", "5"]) == 0
    assert "Pilot sample: 3 records (1 of the 1 records the automation included, 2 of the 2" in capsys.readouterr().out
    assert cli.main(["pilot", "alpha"]) == 1  # the sheet exists: no silent overwrite
    from openpyxl import load_workbook

    sheet = alpha / "pilot.xlsx"
    wb = load_workbook(sheet)
    ws = wb["Pilot"]
    head = [c.value for c in ws[1]]
    assert head[:3] == ["decision", "note", "record"] and "rater1" not in head  # blind
    col = {r[2].value: r[0].row for r in ws.iter_rows(min_row=2)}
    keys = {k for k in col}
    rec = {r["file"]: r for r in json.loads((alpha / "screening" / "screening.json").read_text())["records"]}
    key = {f: rec[f]["bibtex_key"] or f for f in rec}
    assert keys == set(key.values())
    ws[f"A{col[key['a_staples.pdf']]}"] = "include"
    ws[f"A{col[key['b_tiede.pdf']]}"] = "include"  # the automation excluded it: a miss
    ws[f"A{col[key['c_extra.pdf']]}"] = "exclude"
    wb.save(sheet)

    assert cli.main(["pilot", "alpha", "--evaluate"]) == 0
    out = capsys.readouterr().out
    assert "you decided 3 of 3" in out and "you include, the automation excluded: " + key["b_tiede.pdf"] in out
    res = json.loads((alpha / "screening" / "pilot.json").read_text())
    assert res["agreement"]["final"]["n"] == 3 and res["agreement"]["final"]["human_include_other_exclude"] == 1
    assert res["estimate"]["recall"] == 50.0 and res["estimate"]["missed"] == 1.0  # 1 found, 1 of 2 excluded missed
    assert "Pilot check against a human" in (alpha / "screening" / "screening.html").read_text()
    assert json.loads((alpha / "screening" / "screening.json").read_text())["human_validation"]["decided"] == 3

    # the build reports prompt versions and the pilot check
    assert cli.main(["build", "alpha", "--run", "r1", "--no-review"]) == 0
    run = alpha / "runs" / "r1"
    archive = json.loads((run / "prompts.json").read_text())
    assert "screening" in archive["templates"] and len(archive["fingerprints"]["set"]) == 12
    assert json.loads((run / "run.json").read_text())["prompts"]["set"] == archive["fingerprints"]["set"]
    gen = json.loads((run / "synthesis_matrix.json").read_text())["generator"]
    assert set(gen["prompts"]["prompts"]) >= {"cells", "conversation"} and gen["prompts"]["changed"] == []
    prisma = json.loads((run / "prisma.json").read_text())
    assert len(prisma["selection_process"]["prompts"]["set"]) == 12 and prisma["human_validation"]["n"] == 3
    tex = (run / "synthesis_matrix.tex").read_text()
    assert "screened a stratified random sample of 3" in tex and "prompt set" in tex
    assert "Prompt version" in (run / "synthesis_matrix.html").read_text()
    capsys.readouterr()
    assert cli.main(["status", "alpha"]) == 0
    assert "Pilot      " in capsys.readouterr().out


def test_prompt_fingerprints_change_with_the_text():
    from synthesis_grunge import prompts

    prompts.configure(None)
    a = prompts.fingerprints(prompts.SCREENING_PROMPTS)
    prompts.configure({"screening": prompts.default_templates()["screening"] + " Be strict."})
    b = prompts.fingerprints(prompts.SCREENING_PROMPTS)
    prompts.configure(None)
    assert a["prompts"]["system"] == b["prompts"]["system"] and a["prompts"]["screening"] != b["prompts"]["screening"]
    assert a["set"] != b["set"] and b["changed"] == ["screening"] and a["changed"] == []
