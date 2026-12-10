---
name: synthesis-grunge
description: Run a literature review with synthesis-grunge (sgr) - PRISMA title/abstract screening by two LLM raters, then a synthesis matrix (themes x sources) from the full-text PDFs with HTML and LaTeX output. Use when the user wants to set up, screen, build, check or report a review project in synthesis-grunge, or asks where a review project stands.
---

# synthesis-grunge

synthesis-grunge (`sgr`) is a command-line tool in this repository. A review is a **project** in
`projects/<name>/`. The tool screens the records (PRISMA 2020), reads the included PDFs and writes a synthesis
matrix: themes are rows, sources are columns, each cell holds notes and verbatim quotes with page numbers.

The researcher makes the decisions; the tool and you prepare them. Never decide on the researcher's behalf what
PRISMA leaves to a human: conflicts of the raters, inclusion of a record, the eligibility criteria.

## First step, every time

Work from the repository root (the folder with `synthesis-grunge.toml` and `pyproject.toml`), then:

```bash
uv run sgr list                       # projects
uv run sgr status <project>           # where it stands and the next step; reads files only
```

`sgr status` ends with a list "Next:". Follow it; it knows the order. `uv run sgr status <project> --json` gives the
same as JSON.

## The workflow

| Step | Who | Command or file |
|---|---|---|
| 1 Create project | you | `uv run sgr new <project>` |
| 2 Research question, themes (with a definition each), inclusion criteria I1..., exclusion criteria E1..., searches | researcher, you help | `projects/<project>/project.toml` |
| 3 Put PDFs and BibTeX exports in | researcher | `projects/<project>/pdfs/` (never into `runs/`) |
| 4 Check the models | you | `uv run sgr ping <project>` |
| 5 Screen | you | `uv run sgr screen <project>` |
| 6 Decide the open conflicts | researcher | `projects/<project>/conflicts.xlsx`, column `decision` |
| 7 Fetch the missing full texts | researcher | `projects/<project>/to_retrieve.csv` -> `pdfs/` |
| 8 Screen again (fast, from the cache) | you | `uv run sgr screen <project>` |
| 8a Optional: check the screening against the researcher | you, then researcher, then you | `uv run sgr pilot <project>` -> `pilot.xlsx` -> `uv run sgr pilot <project> --evaluate` |
| 9 Synthesis | you | `uv run sgr build <project>` -> `runs/<date_time>/` |
| 10 Check and report | researcher, you help | `generated.bib`, quotes not found, HTML view, LaTeX |

A build takes minutes to hours (many LLM calls). Run it in the foreground with a long timeout or tell the user to
start it in their terminal; never start a second build of the same project at the same time.

## Rules

- **Never read, print or edit `.env`.** It holds the API keys. Keys are referenced by name (`api_key_env`).
- **Never use `--no-cache` unless the user asks.** It asks every model again; screening decisions may change.
- **New PDFs go into `projects/<project>/pdfs/`.** `runs/<run>/` is a frozen copy of one synthesis; do not change it.
- **Do not edit or delete `.cache/`** (LLM answers and `pdf_ids.json`, the fixed numbers S01... of the PDFs).
- **Conflicts and inclusion are the researcher's decisions.** You may summarise a conflict (title, abstract, both
  ratings) to help; the researcher fills in `decision`. A decision there stands in every later run.
- **Changing criteria, themes or models re-screens.** Tell the user before: new answers mean new conflicts.
- **The pilot is blind.** Never fill in `pilot.xlsx` and never show the researcher the models' ratings of the
  sampled records before `--evaluate`; that would void the check. Draw the sample only once the criteria are final.
- **Prompts are versioned.** Each run records SHA-256 fingerprints of its prompts (`run.json`, `prompts.json`). If
  the user edits a prompt, say that the version changes and the affected steps will be asked again.
- Leave the user's own files in a project (notes, LaTeX drafts in a run folder, own subfolders) alone.

## Reading the results

- `screening/screening.html`: PRISMA documentation (search, criteria, flow diagram, every record with both ratings).
- `runs/<run>/synthesis_matrix.html`: PRISMA chapter, matrix, run information, workflow diagram.
- `runs/<run>/synthesis_matrix.tex`: report for LaTeX. Compile inside the run folder:
  `latexmk -lualatex synthesis_matrix.tex` (`pdflatex` works too).
- Quotes carry `verified` and `match` (`exact`, `punctuation`, `omission`); `verified: false` needs a human check.
- `generated.bib`: entries the tool guessed from a PDF; each carries a note "please check" until the user checks it.

## More

- Every command and option, what each writes: [references/commands.md](references/commands.md)
- What lives where in a project: [references/project-layout.md](references/project-layout.md)
- Models, thinking models, errors and what to do: [references/troubleshooting.md](references/troubleshooting.md)
- The full documentation: `README.md`; the workflow diagram: `docs/workflow.dot`.
