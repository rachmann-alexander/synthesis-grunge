# Project layout

On top: only what the researcher edits or acts on. Below: what the program writes.

```
projects/<project>/
  project.toml          researcher: research question, [[search]], themes, criteria, models for this project
  pdfs/                 researcher: PDFs and BibTeX exports; new PDFs always go here
  generated.bib         researcher checks: entries guessed from PDFs without a BibTeX entry
  conflicts.xlsx        researcher decides: conflicts of the two raters (column decision)
  to_retrieve.csv       researcher fetches: included records without a PDF
  pilot.xlsx            researcher decides (optional): blind sample to check the screening
  screening/            program: current state of matching and screening
    screening.json/.html  PRISMA log and view
    included.bib          all BibTeX entries merged
    bibliography.json     matching of PDFs and entries
    conflicts.csv         the conflicts as CSV (conflicts.xlsx wins)
    pilot_sample.json     the pilot sample and its strata (kept out of the sheet: blind)
    pilot.json            evaluation of the pilot: agreement, kappa, estimated sensitivity
  runs/<date_time>/     program: one folder per build; unchanged afterwards
    pdfs/                 copies of the PDFs of this synthesis
    synthesis_matrix.json/.html/.tex, included.bib, bibliography.json, prisma.json, run.json
    prompts.json          the prompt texts of this run with their SHA-256 fingerprints
  .cache/               program: LLM answers, pdf_ids.json; do not touch
```

`project.toml` essentials:

```toml
[synthesis]
research_question = "..."
themes = [
  { label = "Type of mobility: How do students move?", description = "Definition the raters and the synthesis use." },
  "A theme without definition",
]

[screening]
inclusion_criteria = ["I1 ...", "I2 ..."]
exclusion_criteria = ["E1 ...", "E2 ..."]   # E0 "not related" always applies
third_rater = false                          # false: the researcher decides conflicts in conflicts.xlsx
uncertain = "include"                        # open or uncertain records go on to the full text
include_files = []                           # manual overrides (BibTeX key or file name)
exclude_files = []

[[search]]                                   # one block per database
source = "..."
query = '''...'''
date_from = "2021"
date_to = "2026"
searched_on = "2026-12-02"
filters = ["..."]
hits = 113                                   # or bibtex = ["export.bib"]: hits are counted from the file
```

Projects of an older layout (all files on top) are moved to this layout on first use.
