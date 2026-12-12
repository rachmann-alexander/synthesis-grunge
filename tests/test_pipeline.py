"""End-to-end test with a fake LLM and generated PDFs (no API key needed)."""

from __future__ import annotations

import json
import re
from pathlib import Path

import pytest
from reportlab.lib.pagesizes import A4
from reportlab.pdfgen import canvas

from synthesis_grunge.cli import main
from synthesis_grunge.llm import parse_json
from synthesis_grunge.pdf import chunk_pages, load_pdfs
from synthesis_grunge.pipeline import Settings, run
from synthesis_grunge.schema import validate

DOCS = {
    "a_staples.pdf": [
        "Black Men and Public Space. Brent Staples. Harper's 1986. doi:10.1000/staples",
        "Women crossed the street when they saw me. I learned to whistle classical music",
    ],
    "b_tiede.pdf": [
        "The Great Strike. Tom Tiede. 1990. doi:10.1000/tiede",
        "Fear shapes how strangers behave in cities at night.",
    ],
}


FILLER = "This line pads the page so that text extraction sees a real document body."


def make_pdf(path: Path, pages: list[str]) -> None:
    c = canvas.Canvas(str(path), pagesize=A4)
    for text in pages:
        c.drawString(50, 800, text[:95])
        if len(text) > 95:
            c.drawString(50, 785, text[95:])
        c.drawString(50, 760, FILLER)
        c.showPage()
    c.save()


class FakeLLM:
    name = "fake:test"

    def __init__(self, exclude: tuple[str, ...] = (), uncertain: tuple[str, ...] = ()):
        self.calls: list[str] = []
        self.generated: list[str] = []
        self.exclude, self.uncertain = exclude, uncertain

    def complete(self, system: str, user: str) -> str:
        self.calls.append(user)
        if user.startswith("Find the DOI"):
            fname = re.search(r"File name: (.+)", user).group(1).strip()
            ids = {"a_staples.pdf": ("10.1000/staples", "Black Men and Public Space"),
                   "b_tiede.pdf": ("10.1000/tiede", "The Great Strike")}
            found = re.search(r"doi:(\S+)", user)
            fallback = (found.group(1), "Something Else Entirely") if found else ("10.9999/invented", "Something Else Entirely")
            doi, title = ids.get(fname, fallback)
            if "Brent Staples" in user and fname not in ids:  # copy of the Staples PDF
                doi, title = ids["a_staples.pdf"]
            return json.dumps({"doi": doi, "title": title})
        if user.startswith("Build a bibliographic record"):
            fname = re.search(r"File name: (.+)", user).group(1).strip()
            self.generated.append(fname)
            return json.dumps({"entry_type": "article", "authors": ["Doe, Jane", "Roe, R."],
                               "title": f"Guessed title of {fname}", "year": "2021", "journal": "Journal of Guesses",
                               "booktitle": None, "publisher": "null", "volume": "3", "number": None,
                               "pages": "1--10", "doi": "10.9999/invented", "url": None})
        if user.startswith("Title/abstract screening"):
            fname = re.search(r"File name: (.+)", user).group(1).strip()
            label = "Staples" if "Brent Staples" in user else "Tiede"
            decision = "exclude" if fname in self.exclude else "uncertain" if fname in self.uncertain else "include"
            return json.dumps({"title": f"Title of {fname}", "abstract": None, "authors": [label], "year": "1986",
                               "doi": None, "decision": decision, "criterion": "E1" if decision == "exclude" else None,
                               "reason": "Reason", "relevant_themes": ["Fear"]})
        if user.startswith("Extract bibliographic"):
            doc_id = re.search(r"Document id: (S\d+)", user).group(1)
            label = "Staples" if "Brent Staples" in user else "Tiede"
            return "```json\n" + json.dumps({
                "authors": [f"{label}, X"], "year": "1986", "title": "T", "venue": None, "doi": None,
                "citation": f"{label}, X. (1986). T.", "column_label": label,
                "summary": f"Summary {doc_id}", "key_concepts": ["fear", "public space"],
            }) + "\n```"
        if user.startswith("Step 1 of building"):
            return json.dumps({"themes": [
                {"label": "Fear", "description": "Fear of strangers"},
                {"label": "Coping", "description": "Coping strategies"},
            ]})
        if user.startswith("Step 3"):
            if "(Staples)" in user:
                return json.dumps({"cells": [
                    {"theme_id": "T1", "addressed": True, "notes": "Women fear him.",
                     "quotes": [{"text": "Women crossed the street when they saw me.", "page": 1}]},
                    {"theme_id": "T2", "addressed": True, "notes": "Whistles.",
                     "quotes": [{"text": "I invented this sentence.", "page": 2}]},
                ]})
            return json.dumps({"cells": [
                {"theme_id": "T1", "addressed": True, "notes": "Fear in cities.",
                 "quotes": [{"text": "Fear shapes how strangers behave", "page": 2}]},
                {"theme_id": "T2", "addressed": False, "notes": "", "quotes": []},
            ]})
        if user.startswith("Use the filled row"):
            return json.dumps({"synthesis": "Both discuss fear.",
                               "agreements": [{"point": "fear exists", "source_ids": ["S01", "S02", "S99"]}],
                               "disagreements": [], "gaps": ["no data"]})
        if user.startswith("Peer review of a synthesis matrix"):
            if "Source S01 (Staples)" in user:
                return json.dumps({"findings": [
                    {"theme_id": "T2", "target": "cell", "type": "quote",
                     "comment": "The quote is not in the source.", "suggestion": "Use the whistling sentence.",
                     "evidence": {"text": "I learned to whistle classical music", "page": 2}},
                    {"theme_id": "T9", "target": "cell", "type": "other", "comment": "unknown theme"},
                ], "assessment": "Mostly accurate."})
            return json.dumps({"findings": [], "assessment": "Accurate."})
        if user.startswith("Revise one row"):
            return json.dumps({
                "cells": {"S01": {"notes": "Whistles classical music to seem harmless.", "remove_quotes": [0],
                                  "add_quotes": [{"text": "I learned to whistle classical music", "page": 2},
                                                 {"text": "An invented quote.", "page": 1}]}},
                "conversation": None,
                "responses": [{"finding": 1, "action": "accepted", "note": "Quote replaced."}]})
        raise AssertionError("unknown prompt")


@pytest.fixture
def pdf_dir(tmp_path: Path) -> Path:
    d = tmp_path / "pdfs"
    d.mkdir()
    for name, pages in DOCS.items():
        make_pdf(d / name, pages)
    return d


def test_run_produces_valid_matrix(pdf_dir: Path):
    result = run(FakeLLM(), pdf_dir, Settings(themes=[], workers=2, review=False))
    assert validate(result) == []
    assert [s["column_label"] for s in result["sources"]] == ["Staples", "Tiede"]
    assert [t["id"] for t in result["themes"]] == ["T1", "T2"]

    fear, coping = result["matrix"]
    q = fear["cells"]["S01"]["quotes"][0]
    assert q["verified"] is True and q["page"] == 2  # page corrected (title is on p. 1)
    assert coping["cells"]["S02"] is None  # empty cell
    assert coping["cells"]["S01"]["quotes"][0]["verified"] is False  # invented quote detected
    assert fear["conversation"]["agreements"][0]["source_ids"] == ["S01", "S02"]  # S99 filtered
    assert any("not found verbatim" in w for w in result["warnings"])


def test_review_and_revision(pdf_dir: Path):
    result = run(FakeLLM(), pdf_dir, Settings(themes=[], workers=2))
    assert validate(result) == []
    rv = result["review"]
    assert [f["id"] for f in rv["findings"]] == ["R1"]  # finding on an unknown theme dropped
    f = rv["findings"][0]
    assert (f["source_id"], f["theme_id"], f["type"]) == ("S01", "T2", "quote")
    assert f["evidence"]["verified"] is True and f["evidence"]["page"] == 2
    assert f["response"] == {"action": "accepted", "note": "Quote replaced."}
    cell = result["matrix"][1]["cells"]["S01"]
    assert cell["notes"] == "Whistles classical music to seem harmless."
    assert [q["text"] for q in cell["quotes"]] == ["I learned to whistle classical music"]
    assert all(q["verified"] for q in cell["quotes"])  # the invented quote of the revision is not taken
    assert rv["revisions"][0]["changed_cells"]["S01"]["before"] == "Whistles."
    assert rv["revisions"][0]["quotes_rejected"] == 1
    assert rv["summary"] == {"reviews_failed": 0, "revisions_failed": 0, "findings": 1, "accepted": 1,
                             "rejected": 0, "cells_changed": 1, "syntheses_changed": 0, "evidence_verified": 1}
    assert rv["assessments"] == {"S01": "Mostly accurate.", "S02": "Accurate."}
    assert not any("not found verbatim" in w for w in result["warnings"])  # the invented quote is gone

    plain = run(FakeLLM(), pdf_dir, Settings(themes=[], workers=2, review=False))
    assert "review" not in plain and "review" not in plain["generator"]["models"]


class BrokenReviewLLM(FakeLLM):
    """Gives unreadable JSON for the review of Tiede and for every revision."""

    def complete(self, system: str, user: str) -> str:
        if (user.startswith("Peer review") and "(Tiede)" in user) or user.startswith("Revise one row"):
            return '{"findings": [ {"theme_id": "T1" "comment": broken'
        return super().complete(system, user)


def test_failing_review_or_revision_does_not_stop_the_run(pdf_dir: Path):
    result = run(BrokenReviewLLM(), pdf_dir, Settings(themes=[], workers=2))
    assert validate(result) == []
    sm = result["review"]["summary"]
    assert sm["reviews_failed"] == 1 and sm["revisions_failed"] == 1
    assert any("Review of S02" in w for w in result["warnings"])
    assert any("Revision of T2" in w and "stays as it was" in w for w in result["warnings"])
    assert result["matrix"][1]["cells"]["S01"]["notes"] == "Whistles."  # unchanged
    assert result["review"]["findings"][0]["response"]["action"] == "no answer"


def test_user_themes_keep_order_and_label(pdf_dir: Path):
    result = run(FakeLLM(), pdf_dir, Settings(themes=["Coping", "Fear"], conversation=False))
    assert [(t["label"], t["origin"]) for t in result["themes"]] == [("Coping", "user"), ("Fear", "user")]
    assert result["themes"][0]["description"] == "Coping strategies"
    assert "keywords" not in result["themes"][0]
    assert all(r["conversation"] is None for r in result["matrix"])


def test_chunking_keeps_page_markers():
    chunks = chunk_pages(["a" * 50, "b" * 50, "c" * 50], max_chars=130)
    assert len(chunks) == 2
    assert "[[PAGE 3]]" in chunks[1]


def test_parse_json_handles_noise():
    assert parse_json('Here: {"a": 1} done') == {"a": 1}


def test_load_pdfs_ids(pdf_dir: Path):
    docs = load_pdfs(pdf_dir)
    assert [d.id for d in docs] == ["S01", "S02"]
    assert "Women crossed" in docs[0].pages[1]


def test_cli_schema_and_validate(tmp_path: Path, pdf_dir: Path, capsys):
    out = tmp_path / "m.json"
    result = run(FakeLLM(), pdf_dir, Settings(themes=[]))
    out.write_text(json.dumps(result), encoding="utf-8")
    assert main(["validate", str(out)]) == 0
    assert main(["schema", "-o", str(tmp_path / "s.json")]) == 0
    assert json.loads((tmp_path / "s.json").read_text())["title"] == "Synthesis Matrix"


def test_verify_quotes_tolerates_punctuation_and_omissions():
    from pathlib import Path as _P

    from synthesis_grunge.pdf import PdfDocument
    from synthesis_grunge.pipeline import verify_quotes

    doc = PdfDocument(id="S01", path=_P("x.pdf"), sha256="0", pages=[
        "Intro text. Boys (2011) describes this circulation as an endlessly dynamic dance , which forms groups.",
        "The program offers exclusive use of two academic buildings for the cohort. Students may access these "
        "buildings at any time during the day or night.",
    ])
    out = verify_quotes(doc, [
        {"text": "Boys (2011) describes this circulation as an “endlessly dynamic dance,” which forms groups", "page": 1},
        {"text": "The program offers exclusive use of two academic buildings... Students may access these buildings "
                 "at any time", "page": 1},
        {"text": "describes this circulation", "page": 1},
        {"text": "Students may access [...] the library at any time", "page": 2},
        {"text": "An invented sentence that is not in the text at all", "page": 2},
    ])
    assert [q.get("match") for q in out] == ["punctuation", "omission", "exact", None, None]
    assert out[1]["page"] == 2 and out[1]["verified"]
    assert not out[3]["verified"] and not out[4]["verified"]


def test_revision_runs_in_batches_and_survives_a_failing_batch(pdf_dir: Path, monkeypatch):
    import synthesis_grunge.pipeline as pl

    monkeypatch.setattr(pl, "REVISE_BATCH", 2)
    calls = []

    class Batches(FakeLLM):
        def complete(self, system, user):
            calls.append(user)
            if '"c2"' in user:  # batch 2 always answers broken JSON (also on the retries)
                return '{"broken'
            return json.dumps({"cells": {}, "conversation": None,
                               "responses": [{"finding": 1, "action": "rejected", "note": "n"},
                                             {"finding": 2, "action": "accepted", "note": "n"}]})

    docs = {d.id: d for d in pl.load_pdfs(pdf_dir)} if hasattr(pl, "load_pdfs") else {}
    theme = {"id": "T1", "label": "Fear", "description": "Fear"}
    row = {"theme_id": "T1", "cells": {"S01": {"notes": "a", "quotes": []}, "S02": {"notes": "b", "quotes": []}},
           "conversation": None}
    sources = [{"id": "S01", "column_label": "Staples"}, {"id": "S02", "column_label": "Tiede"}]
    findings = [{"source_id": "S01" if i % 2 else "S02", "theme_id": "T1", "target": "cell", "type": "inaccurate",
                 "comment": f"c{i}", "suggestion": "", "evidence": None} for i in range(5)]
    r = pl.revise_row(Batches(), theme, row, findings, docs, sources, pl.Settings(themes=[]))
    assert r["batches"] == 3 and len(r["failed_batches"]) == 1
    assert [f["response"]["action"] for f in findings] == ["rejected", "accepted", "no answer", "no answer", "rejected"]
    assert "Staples" in calls[0] and "Tiede" in calls[0]  # batch 1 concerns S02 and S01


def test_user_theme_description_wins(pdf_dir: Path):
    result = run(FakeLLM(), pdf_dir, Settings(themes=["Coping", "Fear"], conversation=False, review=False,
                                              theme_descriptions={"Fear": "Only fear of strangers in public."}))
    assert result["themes"][0]["description"] == "Coping strategies"  # from the LLM
    assert result["themes"][1]["description"] == "Only fear of strangers in public."


def test_pdf_ids_stay_when_pdfs_are_added(tmp_path: Path):
    """Ids are part of the prompts; shifting ids would make the cache miss and the raters decide again."""
    from synthesis_grunge.pdf import load_pdfs

    pdfs = tmp_path / "pdfs"
    pdfs.mkdir()
    make_pdf(pdfs / "b.pdf", ["Text b, long enough to count as text."])
    make_pdf(pdfs / "d.pdf", ["Text d, long enough to count as text."])
    assert [(d.path.name, d.id) for d in load_pdfs(pdfs)] == [("b.pdf", "S01"), ("d.pdf", "S02")]
    make_pdf(pdfs / "a.pdf", ["Text a, long enough to count as text."])  # sorts first
    assert [(d.path.name, d.id) for d in load_pdfs(pdfs)] == [("a.pdf", "S03"), ("b.pdf", "S01"), ("d.pdf", "S02")]
    assert [d.id for d in load_pdfs(pdfs, only=["d.pdf"])] == ["S02"]
    assert (tmp_path / ".cache" / "pdf_ids.json").is_file()


class PartlyBrokenReviewLLM(FakeLLM):
    """Two-part sources: the review of part 1 of Staples gives unreadable JSON."""

    def complete(self, system: str, user: str) -> str:
        if user.startswith("Peer review") and "Source S01 (Staples) (part 1 of 2)" in user:
            self.calls.append(user)
            return '{"findings": [ broken'
        if user.startswith("Merge these partial notes"):
            self.calls.append(user)
            return json.dumps({"notes": "Merged notes."})
        return super().complete(system, user)


def test_review_of_a_long_source_part_by_part(pdf_dir: Path):
    llm = PartlyBrokenReviewLLM()
    result = run(llm, pdf_dir, Settings(themes=[], workers=1, max_chars=200))
    assert validate(result) == []
    reviews = [c for c in llm.calls if c.startswith("Peer review")]
    assert reviews and all("(part " in c and "is only part" in c and "may come from another part" in c
                           for c in reviews)
    # part 1 of Staples failed, part 2 counts: the source is reviewed, the run reports the failed part
    assert result["review"]["summary"]["reviews_failed"] == 0
    assert [f["source_id"] for f in result["review"]["findings"]] == ["S01"]
    assert any("Review of S01" in w and "part 1 of 2" in w and "other parts count" in w
               for w in result["warnings"])


def test_review_prompt_of_a_one_part_source_is_unchanged():
    """The part note must not change one-part prompts: their cached review answers stay valid."""
    from synthesis_grunge import prompts
    one = prompts.review("S01", "Staples", [], [], "text", 1, 1, "English")
    assert "Source S01 (Staples).\n" in one and "is only part" not in one
    two = prompts.review("S01", "Staples", [], [], "text", 1, 2, "English")
    assert "Source S01 (Staples) (part 1 of 2).\n\nThe source text below is only part 1 of 2" in two
