# synthesis-grunge

synthesis-grunge turns a folder of PDF sources into a synthesis matrix and writes it as JSON.
It follows the Northshore library guide (<https://library.northshore.edu/c.php?g=1320100&p=9710118>):
themes form the rows, sources the columns, notes and quotes fill the cells. An LLM does the reading.

## Workflow

![Workflow](docs/workflow.svg)

`docs/workflow.svg` draws the whole workflow: your steps, the steps of the program, and which command runs which
phase. Every `synthesis_matrix.html` shows it in its last chapter. `docs/workflow.puml` has the same content.

| Command | 1 BibTeX | 2 Screening | 3 Synthesis | 4 Review | Output |
|---|---|---|---|---|---|
| `sgr status` | where a project stands and what to do next; reads files only |||||
| `sgr pilot` | optional, after the screening: checks it against your own blind decisions on a random sample |||||
| `sgr ping` | tests every model with a short question; changes nothing |||||
| `sgr bib` | yes | – | – | – | `included.bib` |
| `sgr screen` | yes | yes | – | – | `screening/`, `conflicts.xlsx`, `to_retrieve.csv` |
| `sgr build` | yes | yes (`--no-screening`: no) | yes | yes (`--no-review`: no) | new run folder `runs/<run>/` |
| `sgr show` | – | – | – | – | HTML and LaTeX of a run again, without any LLM |

Every LLM answer is cached in `.cache/`: a second run asks the models only what changed.
Each PDF keeps its number (S01, S02 …) for good (`.cache/pdf_ids.json` in the project folder): new PDFs get the
next free number, so adding PDFs never changes the questions about the others. Do not edit or delete that file.

A build runs these stages:

1. **BibTeX matching** (only if `pdfs/` holds `.bib` files). The LLM reads DOI and title from the first pages
   of each PDF. The program assigns each PDF to a BibTeX entry and writes `included.bib`.
2. **Screening (PRISMA).** Two LLM raters decide independently on title and abstract. A record is included if
   both include it and excluded if both exclude it. The remaining conflicts go to a third LLM rater by default,
   or to the human reviewer when `third_rater = false`.
3. **Read sources.** pypdf extracts the text page by page. The LLM reads the first pages and returns authors,
   year, title, full citation (default APA 7), column label (surnames) and a short overview.
4. **Determine themes.** You set themes, or the LLM proposes them from the overviews and the research question.
   Each theme gets a one-sentence description. Your own definition wins: write the theme as a table,
   `{ label = "Type of mobility", description = "How students change the place of learning ..." }`. The screening
   sees it too.
5. **Fill the matrix.** The LLM reads each source in full (long texts in chunks with page markers) and writes
   notes and verbatim quotes with page numbers per theme. If a source does not address a theme, the cell stays `null`.
6. **Verify quotes.** The program searches each quote in the PDF text. Found quotes get `"verified": true`
   and the correct page; `match` says how: `exact`; `punctuation` (only punctuation, quote marks, dashes or
   spaces differ, which PDF extraction often changes); `omission` (the quote leaves something out with "…" or
   "[…]", and every part is in the text, in order). Quotes it cannot find stay marked `false`.
7. **Conversation between the sources.** Per theme the LLM writes a synthesis with agreements, disagreements
   and gaps. It uses only verified quotes.
8. **Review and revision.** A second model (role `review`) checks, per source, the cells and every statement of
   the syntheses that cites the source against its full text. It reports findings (unsupported, inaccurate,
   missing, misattributed, quote) with a suggestion and a verbatim quote from the source as evidence; the program
   checks each evidence quote against the PDF. A source longer than `[reading] max_chars` is reviewed part by
   part; the prompt then tells the model that it sees only one part (`{{part_note}}`), so that it does not flag
   quotes from other parts as missing, and limits it to 10 findings per part. A failing part is reported; the
   other parts count. Then the model of role `revise` (without an entry: the default
   model) works the findings into each row: it accepts or rejects each finding and revises cells and syntheses.
   New quotes of the revision are kept only if they appear verbatim in the PDF. A theme with many findings is
   revised in batches of 15, so that no answer runs into the model's output limit. The JSON keeps the findings, the
   answers and the notes before the revision (`review`); the HTML view shows them per theme. `--no-review` or
   `[reading] review = false` switches the step off.

`docs/workflow.puml` (PlantUML) and `docs/workflow.dot` (Graphviz) show the workflow; every HTML view contains it as its last chapter.

## Installation

```bash
git clone <repo> synthesis-grunge && cd synthesis-grunge
uv sync --extra dev                  # creates .venv with all dependencies
cp .env.example .env                 # then put your API keys into .env (never into the TOML files)
uv run sgr init                      # writes synthesis-grunge.toml if it is missing
```

Every command runs as `uv run sgr …` (or `sgr …` in an activated `.venv`). `sgr` is the short form of
`synthesis-grunge`. Git ignores `.env`, `synthesis-grunge.toml` (your local configuration) and `projects/`
(your data); see `.gitignore`.

## Quick start

```bash
uv run sgr new my-review                     # creates projects/my-review/ with project.toml
# put PDFs and BibTeX exports into projects/my-review/pdfs/
# write research question, searches, themes and criteria into projects/my-review/project.toml
uv run sgr status my-review                  # where does it stand, what next?
uv run sgr ping my-review                    # do all models answer?
uv run sgr screen my-review                  # BibTeX matching and screening (PRISMA)
# decide the open conflicts in projects/my-review/conflicts.xlsx, put the PDFs of to_retrieve.csv into pdfs/
uv run sgr screen my-review                  # again: takes your decisions, answers come from the cache
uv run sgr pilot my-review                   # optional: random sample for your own blind decisions (pilot.xlsx)
uv run sgr pilot my-review --evaluate        # compares your decisions with the raters
uv run sgr build my-review                   # synthesis: new run in projects/my-review/runs/<date_time>/
uv run sgr show my-review --open             # HTML view of the latest run
```

## Projects

Each synthesis is a project with its own folder under `projects/`. Sources, settings, results and cache of a
project live only there. Git ignores `projects/`; the data stays local.

On top of a project lies only what you edit or act on; what the program writes lies below.

```
projects/re-domain-knowledge/
  project.toml              you: research question, searches, themes, criteria, models for this project only
  pdfs/                     you: the sources and the BibTeX export(s); new PDFs always go here
  generated.bib             you check: BibTeX entries generated for PDFs without one
  conflicts.xlsx            you decide: conflicts of the two raters
  to_retrieve.csv           you fetch: included records without a PDF
  pilot.xlsx                you decide (optional): blind sample to check the screening against your own decisions
  screening/                program: current state of BibTeX matching and screening
    screening.json/.html      PRISMA log and view
    included.bib              all BibTeX entries merged, with file = {pdfs/...}
    bibliography.json         matching of PDFs and BibTeX entries
    conflicts.csv             the conflicts as CSV (conflicts.xlsx wins)
    pilot_sample.json, pilot.json   the pilot sample with its strata; its evaluation
  runs/2026-12-01_1905/     program: one folder per build; it does not change afterwards
    pdfs/                     copies of the PDFs of this synthesis: a fixed set per run
    synthesis_matrix.json     the result
    synthesis_matrix.html     the view (PRISMA documentation, matrix, run information, workflow)
    synthesis_matrix.tex      the report for LaTeX, with included.bib of this run
    prisma.json, run.json     screening of this run; log: models, settings, prompt versions, PDFs, duration, warnings
    prompts.json              the texts of all prompts of this run, with their SHA-256 fingerprints
  .cache/                   program: LLM answers and pdf_ids.json (fixed numbers S01 ... of the PDFs); do not touch
```

Projects of the older layout (all files on top) move to this layout on first use.

```bash
uv run sgr new re-domain-knowledge         # creates projects/re-domain-knowledge/
# put PDFs and .bib into projects/re-domain-knowledge/pdfs/, fill in project.toml
uv run sgr build re-domain-knowledge       # new run in runs/<date_time>/
uv run sgr list                            # all projects with PDFs, runs and latest result
uv run sgr show re-domain-knowledge --open # HTML view of the latest run in the browser
```

## BibTeX matching

Put one or more BibTeX exports with abstracts (e.g. from IEEE Xplore) into `pdfs/`. They are optional: journals often deliver
no BibTeX file, and some PDFs come from elsewhere. Before the screening the program:

1. reads all `.bib` files in `pdfs/` and `generated.bib` in the project folder, and drops duplicate entries
   (same DOI or title across files);
2. assigns each PDF to an entry: by the entry's `file` field, else by DOI (the LLM reads it from the PDF, and it
   must appear in the PDF text), else by title similarity (≥ 0.92);
3. **generates an entry for every PDF without one.** The LLM builds it from the first two and the last page
   (role `bibmatch`, prompt `bibentry`). The entry is a best guess; a DOI is kept only if it appears in the PDF.
   The program appends it to `generated.bib` with the field
   `note = {Generated by synthesis-grunge from the PDF (best guess); please check and then delete this note.}`;
4. writes `included.bib`: all entries, each matched one with `file = {pdfs/<name>.pdf}`;
5. writes `bibliography.json` with the matching.

Check the generated entries in `generated.bib`: correct them there and delete the `note` field. Later runs keep
your corrections; they match the entry through its `file` field and generate nothing again. As long as the note
is present, the HTML view and `sgr bib` list the entry as "to check". The input `.bib` files in `pdfs/` stay
untouched.

Identical copies of a PDF (same file content, e.g. `x.pdf` and `x (1).pdf` after downloading twice) get no entry of
their own: the first in name order counts, the others are ignored and not counted in the PRISMA flow.

Unchecked generated entries matter only for the sources that go into the synthesis. The HTML view lists only those;
the others need no check.

Only PDFs without extractable text (scans) stay without an entry; they enter neither screening nor synthesis.
Each source in the matrix carries its `bibtex_key`.

```bash
synthesis-grunge bib re-domain-knowledge   # only the matching; exit code 1 if something needs your attention
```

Assign each export to its search with `bibtex = "<file>.bib"` in `[[search]]`. Then the entries of that export
are the records of this source in the PRISMA flow, and the other searches count with their `hits`. Works found in
several sources count as duplicates. Without any export, the PDFs in the project folder are the records.

## Screening before the synthesis (PRISMA)

Before the synthesis, a title/abstract screening sorts out the records that do not fit the research question
and the themes. Title and abstract come from the BibTeX entry if it has an abstract; otherwise the LLM copies them
from the first pages of the PDF. BibTeX entries **without a PDF** are screened as well (e.g. an export of several
hundred records, downloaded only as BibTeX with abstracts). The LLM decides on title and abstract only: include,
exclude or uncertain. Uncertain cases are included by default.

The synthesis reads full texts only. Included entries without a PDF count as "reports not retrieved"; the
screening lists them in `to_retrieve.csv` in the project folder (key, authors, year, title, DOI, URL). Put their
PDFs into `pdfs/` and run again: the program matches them with their entries, and they enter the synthesis.
A record screened on its BibTeX abstract gets the same prompt with and without its PDF, so a later run reuses the
cached decision: the arrival of a PDF does not change the screening result.

```bash
synthesis-grunge screen re-domain-knowledge   # screen only, check the result
uv run sgr build re-domain-knowledge    # screens again (from the cache) and synthesises only included PDFs
```

Criteria and corrections go into `project.toml`:

```toml
[screening]
inclusion_criteria = ["Empirical or conceptual work on requirements engineering"]
exclusion_criteria = ["No peer review"]       # becomes E1; E0 "not related to question and themes" always applies
uncertain = "include"
raters = 2                                    # 2: two raters, with an optional third rater; 1: one model decides
third_rater = true                            # true: a third LLM decides conflicts; false: you decide them
include_files = []                            # include manually (PDF file names or BibTeX keys)
exclude_files = ["Survey on Differences ….pdf"]  # exclude manually
```

**Two raters.** With `raters = 2` (default), the models of the roles `screening` (rater 1) and `screening2`
(rater 2) screen every record independently with the same prompt. Both include: included. Both exclude:
excluded. Every other combination (disagreement, or uncertain from one rater) is a conflict.
A rater that returns no valid answer also counts as a conflict.

By default (`third_rater = true`), conflicts go to rater 3 (`screening3`). If rater 3 includes or excludes the
record, that decision stands; if rater 3 is uncertain or fails to answer, `uncertain` decides. Use three different
models; `build` and `screen` warn if two raters share a model.

Set `third_rater = false` when the conflicts should be decided by the human reviewer. `screen` and `build` write
them to `conflicts.xlsx` (Excel, with drop-down lists and a sheet "How to") and `conflicts.csv` in the project
folder: title, year, abstract, both ratings with their reasons, and the columns `decision` (`include` or `exclude`),
`criterion` (e.g. `E1`) and `note`. Fill in either file; a decision in `conflicts.xlsx` wins over one in
`conflicts.csv`. Close the workbook before the run, or the program cannot write it again (the CSV is written
anyway). The next `screen` or `build` takes your decisions as manual decisions (`decided_by: human`). Conflicts
you have not decided count as uncertain, and `uncertain` decides. Decisions stay in the files when they are written
again.

`screening.json` keeps the available ratings per record (`ratings`, `consensus`) and the agreement of raters 1 and 2
(`flow.screening.rater_agreement`: percent, Cohen's kappa, PABAK, conflicts, decisions of rater 3 or the human
reviewer).
Kappa is low when almost all records are excluded, even with high agreement; PABAK (prevalence-adjusted
bias-adjusted kappa, three categories) corrects for that. The HTML shows them in
the criteria section and in the column "Raters"; the LaTeX file describes the procedure. If the fallback model
answers for a rater, the rating names it, and the summary counts these cases.

**Pilot check against a human.** Two models agreeing with each other says nothing about how well they agree with
you. `uv run sgr pilot <project>` draws a stratified random sample from the current screening: by default 30 of the
records the automation included (include, or uncertain under `uncertain = "include"`) and 70 of those it excluded
(`--included N`, `--excluded N`, `--seed N`; the seed makes the sample reproducible). It writes `pilot.xlsx` with
title and abstract only, without the ratings; the strata stay in `screening/pilot_sample.json`. Decide each record
in the column `decision`, then run `uv run sgr pilot <project> --evaluate`. It compares you with rater 1, rater 2
and the final automated decision (agreement, Cohen's kappa, both kinds of disagreement; a rater's "uncertain" counts
as include) and estimates, weighted by the size of the strata, the sensitivity of the automated screening and the
number of relevant records it missed. The result goes into `screening/pilot.json`, `screening.json`
(`human_validation`), the HTML and the LaTeX methods. Your pilot decisions do not change the screening; to include a
record the automation missed, add it to `include_files`. An existing `pilot.xlsx` is never overwritten without
`--force`. Draw the sample after the criteria are final: a changed screening prompt makes the pilot outdated.

**Prompt versions.** Every screening and every run records a SHA-256 fingerprint (12 hex digits) of each prompt it
used and one over the whole set, plus the prompts that differ from the tool's defaults (`selection_process.prompts`
in `screening.json`, `generator.prompts` in `synthesis_matrix.json`, `prompts` in `run.json`). Each run keeps the
full texts in `prompts.json`. The run information in the HTML and the LaTeX methods name the version.

The result is `screening.json` in the project folder and `runs/<run>/prisma.json` per run.
The file follows the PRISMA 2020 flow diagram:

- `flow.identification`: identified records, duplicates and other records removed before screening
- `flow.screening`: screened records, exclusions by reason, split into LLM and manual decisions
- `flow.included`: included studies
- `records`: per PDF title, abstract, decision, criterion, reason and who decided
- `processed_files`, `excluded_files`, `included_files`: the three file lists
- `eligibility_criteria` and `selection_process`: criteria, model and procedure (PRISMA checklist items 5 and 8)

The search goes into `[[search]]` in `project.toml` (source, query, period, date, filters, hits). It appears in the
JSON and in the HTML (PRISMA checklist items 6 and 7).

The flow diagram is in `screening.html` in the project folder and at the top of
`runs/<run>/synthesis_matrix.html`. Without research question, themes and inclusion criteria `build` skips the
screening; `--no-screening` switches it off for one run. Source ids (S01, S02 …) stay the same across screening
and synthesis.

## Viewing the result

Each run writes `synthesis_matrix.html` next to `synthesis_matrix.json`. `show` rebuilds it, e.g. for an older run
with `--run 2026-12-01_1921`. The page follows the layout of the
[static book webpage template](https://github.com/leo-aa88/static-book-webpage-template): a sidebar with
light/dark toggle, font size and a numbered table of contents; every entry links to its section, and the entry
of the section in view is highlighted. Everything is visible, there are no tabs. On narrow screens the table of
contents sits above the content. The page needs no internet connection.

Every `build` copies the PDFs of the synthesis to `runs/<run>/pdfs/`. The links of the matrix and the `file`
fields of the run's `included.bib` point to these copies, so a run folder is complete on its own and stays the
same when `pdfs/` changes. Links of excluded records point to the project's `pdfs/`. Older runs without their
own copies link to the project's `pdfs/`.

1. **Literature search and screening (PRISMA 2020)**, if screened
   1. Information sources and search strategy
   2. Matching of PDFs and BibTeX entries
   3. Eligibility criteria and selection process
   4. PRISMA flow diagram
   5. Records (filterable, with links to the PDFs)
2. **Synthesis matrix**
   1. Overview: themes × sources. A green cell addresses the theme; it shows the number of quotes and the start of
      the note. A click on a theme, cell or column header jumps to its section.
   2. Themes: one section per theme with description, conversation between the sources (agreements,
      disagreements, gaps) and the notes and quotes of every source. Each quote links to its PDF page; orange
      marks quotes the program did not find verbatim in the PDF.
   3. Sources: citation, BibTeX key, overview and the themes each source addresses
3. **Run information**: models, settings, configuration files, warnings
4. **Workflow of the investigation**: models and numbers of this run per step, and the workflow diagram
   (`docs/workflow.dot`, same content as `docs/workflow.puml`; rendered to `src/synthesis_grunge/data/workflow.svg`
   with `dot -Tsvg docs/workflow.dot -o src/synthesis_grunge/data/workflow.svg`)

`screening.html` in the project folder has the same layout with the PRISMA chapter only.

Next to the HTML view each run writes `synthesis_matrix.tex`, a LaTeX text for a paper:

1. Research question (prose)
2. Information sources and search strategy (prose)
3. Eligibility criteria (table) and selection process
4. PRISMA 2020 flow diagram (TikZ figure)
5. Results per theme: description, conversation between the sources, agreements, disagreements, gaps (prose;
   without the notes and quotes per source)
6. Method disclosure: tool, models per step, settings, quote verification, warnings (prose)

The bibliography is `included.bib` of the run, processed with BibTeX (`plainnat`); BibTeX prints only the cited
entries. The program writes `included.bib` LaTeX-safe (`&`, `%`, `#`, `_` escaped outside URLs and DOIs, titles in
braces to keep their capitalisation). References to sources such as "Staples (S01)" become `\citet`/`\citep` with
their BibTeX keys. Compile in the run folder with
`lualatex synthesis_matrix && bibtex synthesis_matrix && lualatex synthesis_matrix && lualatex synthesis_matrix`
(pdflatex works as well). Unchecked generated BibTeX entries keep their note, so it shows in the bibliography.

The PDF links point relatively into the project's `pdfs/` folder; the file only works inside the project folder.

A project can be given by name (`re-domain-knowledge`) or path (`projects/re-domain-knowledge`).
A second run without changes costs nothing: it uses the project cache. `--run NAME` gives a run a fixed name
instead of date and time; an existing run of that name is overwritten.

## Configuration

The configuration has two levels, like paper-grunge:

- **`synthesis-grunge.toml`** in the working directory applies to all projects: providers, default models,
  projects folder, parallelism. `--config` picks another file.
- **`project.toml`** in the project folder applies to this project only. Allowed there: `[project]`, `[[search]]`,
  `[synthesis]`, `[screening]`, `[reading]`, `[models]`, `[llm]` and `[prompts]`.

API keys live in `.env` next to `synthesis-grunge.toml`, never in a TOML file.

```bash
synthesis-grunge init                       # writes synthesis-grunge.toml and .env.example
cp .env.example .env                        # fill in the keys
synthesis-grunge models re-domain-knowledge # shows which role uses which model and where the setting comes from
synthesis-grunge ping                       # sends each model a tiny request
synthesis-grunge available kiconnect        # lists the models of a provider with their ids
```

Values apply in this order; later ones win:

1. built-in defaults
2. `synthesis-grunge.toml` or `--config FILE`
3. `projects/<name>/project.toml`
4. environment variables `SG_MODEL_<ROLE>`, e.g. `SG_MODEL_CELLS=openai:gpt-5.6-sol`
5. command line, e.g. `--model cells=ide3:Qwen/Qwen4-35B-A3B` or `-t theme`

The global file has these sections:

- `[synthesis]`: defaults for language, citation style and number of themes
- `[screening]`: screening on or off, policy for uncertain cases
- `[reading]`: chunk size, quotes per cell, conversation on or off
- `[run]`: projects folder, parallel calls, cache on or off
- `[llm]`: temperature, max tokens, timeout
- `[models]`: model per role in the form `provider:model`
- `[providers.<name>]`: own providers with `type`, `base_url`, `api_key_env`, `extra_body`
- `[prompts]`: the prompts of all steps

Each role can use another model:

| Role | Task | Default |
|---|---|---|
| `bibmatch` | read DOI and title of each PDF; generate entries for PDFs without one | `anthropic:claude-sonnet-5-5` |
| `screening` | screening rater 1: copy title and abstract, decide on inclusion | `default` |
| `screening2` | screening rater 2: decides independently (use another model) | `default` |
| `screening3` | optional screening rater 3: decides conflicts of raters 1 and 2 | `default` |
| `describe` | read the first pages: metadata, full citation, overview | `anthropic:claude-sonnet-5-5` |
| `themes` | determine themes and describe them in one sentence | `default` |
| `cells` | read sources in full, fill the cells | `default` |
| `conversation` | conversation between the sources per theme | `default` |
| `review` | check the matrix against the full text of each source, give feedback | `default` |
| `revise` | work the feedback of the reviewer into the matrix | `default` |
| `fallback` | replacement when a model fails or returns no valid JSON | none |

Without a configuration file `default` is `anthropic:claude-opus-5-5`. The template from `synthesis-grunge init`
uses the own server `ide3` with native model names: Qwen4 as `default`, `describe` and `bibmatch`, DeepSeek-V4.1-Flash
as `fallback` and for `themes`. The run warnings tell how often the fallback stepped in.
Built-in providers: `anthropic` (`claude`), `openai`, `xai` (`grok`), `gemini` (`google`) and `ollama`
(`local`, no key). A self-hosted server goes into the global file:

```toml
[providers.ide3]
type = "openai_compatible"
base_url = "https://ai.ide3.de/api"
api_key_env = "IDE3_API_KEY"
extra_body = { chat_template_kwargs = { enable_thinking = false } }
```

`extra_body` is merged into every request to this provider; here it switches off the thinking of the models.
Fields for one model only go into `[providers.<name>.model_extra_body."<model>"]`; they are merged into
`extra_body`. Example, a switch for one model only:

```toml
[providers.ide3.model_extra_body."<model>"]
reasoning_effort = "low"
```

Fields there replace fields of the request, e.g. `max_tokens = 32000` for a model that thinks a lot. Some servers
ignore these switches. Which one works, `scripts/probe_thinking.py` finds out: it sends the same screening question
with each switch (`chat_template_kwargs`, `thinking`, `reasoning_effort`, `think`, `/nothink`) and reports time,
answer, reasoning and valid JSON: `uv run python scripts/probe_thinking.py <project> ide3:<model>`. On ide3 (Open
WebUI), tested 2026-12-12, `enable_thinking = false` (set for the whole provider) turns the thinking of
DeepSeek-V4.1-Flash and Qwen4-35B-A3B off. ide3 swaps models from time to time; use the native model names, not the
aliases `smallbrain`/`ultrabrain`, so that every run records which model worked, and test a new model with the script. For servers that react to a text at the end of the prompt,
`model_prompt_suffix = { "<model>" = " /nothink" }` in `[providers.<name>]` appends it to every prompt of that
model. The suffix is not part of the cache key, so cached answers stay valid.

In the screening, the fallback model never answers for a rater if it is the model of another rater; the rating
then counts as failed, which makes the record a conflict.

Thinking that a model writes into its answer (`<think>…</think>`) is removed before the JSON is read.
`max_concurrent = 2` limits the parallel requests to a provider, for servers that answer HTTP 429 "too many
concurrent requests". Newer OpenAI models that reject `max_tokens` or a temperature other than the default are
recognised; the program then sends `max_completion_tokens` and no temperature. A failing review of one source or
revision of one theme does not stop the run; the run warnings name it.
A single project can then use it in its `project.toml`:

```toml
[models]
cells = "ide3:Qwen/Qwen4-35B-A3B"
```

## Prompts

The prompts of all steps live in the `[prompts]` section of `synthesis-grunge.toml`; `synthesis-grunge init`
writes them there. A project can override single prompts in its `project.toml`. A missing prompt falls back to
the package default.

| Prompt | Step | Placeholders |
|---|---|---|
| `system` | system prompt of all steps | none |
| `bibmatch` | DOI and title for the BibTeX matching | `doc_id`, `filename`, `excerpt` |
| `bibentry` | BibTeX entry for a PDF without one | `doc_id`, `filename`, `excerpt` |
| `screening` | title/abstract screening | `research_question`, `themes`, `inclusion_criteria`, `exclusion_criteria`, `language`, `doc_id`, `filename`, `excerpt` |
| `describe` | metadata and overview | `doc_id`, `filename`, `citation_style`, `language`, `excerpt` |
| `themes` | determine themes | `research_question`, `task`, `sources`, `language` |
| `themes_task_fixed` | task when themes are given | `themes` |
| `themes_task_free` | task when the LLM proposes themes | `n_themes` |
| `cells` | fill the cells of one source | `doc_id`, `column_label`, `part`, `themes`, `language`, `max_quotes`, `chunk` |
| `merge_notes` | merge notes of long sources | `theme_label`, `column_label`, `language`, `notes` |
| `conversation` | conversation between the sources | `theme_label`, `theme_id`, `theme_description`, `cells`, `language` |
| `review` | review of one source against the matrix | `doc_id`, `column_label`, `part`, `part_note` (empty for a one-part source), `themes`, `matrix`, `language`, `chunk` |
| `revise` | revision of one row with the findings | `theme_label`, `theme_id`, `theme_description`, `cells`, `conversation`, `findings`, `language` |

Write placeholders as `{{name}}`. Curly braces in a prompt's JSON example stay as they are. A typo in a placeholder
stops the start with a message. Each prompt must ask for the JSON format its step evaluates. Changed prompts
bypass the cache automatically.

## Command reference

`<project>` is the name of a folder in `projects/` or a path to a project folder. Commands that use models take
`-c FILE` (another global TOML file) and `-m ROLE=PROVIDER:MODEL` (another model for one role, repeatable).
A command started inside a project or run folder works from the nearest folder with `synthesis-grunge.toml`.

| Command | What it does | Writes |
|---|---|---|
| `sgr init [--force]` | creates the global configuration | `synthesis-grunge.toml`, `.env.example` |
| `sgr new <project>` | creates a project folder | `projects/<project>/project.toml`, `pdfs/` |
| `sgr status <project> [--json]` | where the project stands and the next steps; reads files only | – |
| `sgr list` | projects with number of PDFs, runs and latest result | – |
| `sgr models [<project>]` | which role uses which model (with the project's settings) | – |
| `sgr available <provider>` | the model ids a provider offers (`--timeout S`) | – |
| `sgr ping [<project>]` | sends a tiny request to every configured model (`--timeout S`) | – |
| `sgr bib <project>` | phase 1: matches PDFs with BibTeX entries | `screening/included.bib`, `screening/bibliography.json`, `generated.bib` |
| `sgr screen <project>` | phases 1 and 2: matching and title/abstract screening by two raters | `screening/…`, `conflicts.xlsx`, `to_retrieve.csv` |
| `sgr pilot <project>` | draws a blind random sample to check the screening against you (`--included N`, `--excluded N`, `--seed N`, `--force`) | `pilot.xlsx`, `screening/pilot_sample.json` |
| `sgr pilot <project> --evaluate` | compares your pilot decisions with the raters; estimates the sensitivity | `screening/pilot.json`, `screening/screening.json/.html` |
| `sgr build <project>` | phases 1 to 5: matching, screening, synthesis, review, output | a new folder `runs/<date_time>/` |
| `sgr show <project>` | writes HTML and LaTeX of a run again, without any model (`--run NAME`, `--open`) | `synthesis_matrix.html/.tex` |
| `sgr validate <file>` | checks a `synthesis_matrix.json` against the schema | – |
| `sgr schema [-o FILE]` | prints the JSON schema | – |

Options of `screen` and `build`:

| Option | Effect |
|---|---|
| `-q "..."`, `--research-question` | research question for this run instead of project.toml |
| `-t "..."`, `--theme` (repeatable), `--themes-file FILE` | themes for this run (.txt one per line, or .json) |
| `--language LANG` | language of notes and syntheses |
| `--workers N` | parallel requests |
| `--no-cache` | asks every model again; screening decisions may change |
| `--open` (screen only) | opens the PRISMA view in the browser |

Options of `build` only:

| Option | Effect |
|---|---|
| `--run NAME` | name of the run folder instead of date_time (an existing run is overwritten) |
| `-n N`, `--n-themes N` | number of themes the LLM proposes, if you set none |
| `--no-screening` | synthesis of all PDFs, without screening |
| `--no-conversation` | no conversation between the sources |
| `--no-review` | no review against the full texts and no revision |

Examples:

```bash
uv run sgr build re-domain-knowledge -q "How is domain knowledge handled in RE?"
uv run sgr build re-domain-knowledge -t "Knowledge elicitation" -m themes=kiconnect:ChatGPT
uv run sgr validate projects/re-domain-knowledge/runs/2026-12-01_1905/synthesis_matrix.json
uv run python scripts/probe_thinking.py re-domain-knowledge ide3:Qwen/Qwen4-35B-A3B   # which switch turns thinking off?
```

Compile the LaTeX report inside the run folder: `latexmk -lualatex synthesis_matrix.tex` (or `lualatex`, `bibtex`,
`lualatex`, `lualatex`; `pdflatex` works too).

## Output format

The JSON file has these main parts:

- `themes`: the rows with id, label, description and origin (`user` or `llm`)
- `sources`: the columns with full citation, column label, file, BibTeX key, SHA-256 and overview
- `matrix`: one object per theme; `cells` maps each source id to a cell or `null`
- `matrix[].conversation`: the synthesis per theme
- `bibliography`: summary of the BibTeX matching (if a `.bib` file exists)
- `screening`: summary of the screening
- `project`: project name, description and run
- `generator`: version, configuration files used and model per role
- `warnings`: scans without text, unverified quotes, themes without a source

```json
{
  "layout": {"rows": "themes", "columns": "sources"},
  "themes": [{"id": "T1", "label": "Knowledge elicitation", "description": "…", "origin": "user"}],
  "sources": [{"id": "S01", "column_label": "Staples", "bibtex_key": "7765511", "citation": "…", "...": "..."}],
  "matrix": [
    {
      "theme_id": "T1",
      "cells": {
        "S01": {"notes": "…", "quotes": [{"text": "…", "page": 2, "verified": true}]},
        "S02": null
      },
      "conversation": {"synthesis": "…", "agreements": [], "disagreements": [], "gaps": []}
    }
  ]
}
```

`synthesis-grunge schema` prints the full schema.

## Limits

- Scanned PDFs without a text layer need OCR first (e.g. `ocrmypdf`). The program reports such files.
- Step 2 of the guide (research the themes, collect search terms) is left out: the search is already done and
  documented in `[[search]]`.
- Notes and syntheses come from the LLM. Check them before use, especially quotes with `"verified": false`.

## Using it with Claude

The repository contains a Claude skill: `.claude/skills/synthesis-grunge/` (`SKILL.md` and three references:
commands, project layout, troubleshooting). Claude Code loads it by itself when it works in this repository;
`CLAUDE.md` points to it. Ask Claude, for example, "Where does my review mobile-learning-spaces stand?" or
"Screen the project again". The skill starts with `sgr status`, follows its next steps, never reads `.env`,
and leaves PRISMA decisions (conflicts, inclusion, criteria) to you.

To use the skill in the Claude app, add the folder `.claude/skills/synthesis-grunge/` as a skill (zipped). There
Claude needs access to this folder on your computer to run `uv run sgr …`.

## Tests

```bash
uv run pytest
```

The tests use a fake LLM and generated PDFs; they need no API key.
