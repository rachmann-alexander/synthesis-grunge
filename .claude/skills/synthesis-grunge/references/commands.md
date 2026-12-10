# Commands

Run from the repository root: `uv run sgr <command>`. `<project>` is a folder name in `projects/` or a path.
Commands that use models take `-c FILE` (another global TOML) and `-m ROLE=PROVIDER:MODEL` (repeatable).

| Command | What it does | Writes | Models |
|---|---|---|---|
| `sgr status <project> [--json]` | where the project stands, next steps | nothing | no |
| `sgr list` | projects with PDFs, runs, latest result | nothing | no |
| `sgr models [<project>]` | which role uses which model | nothing | no |
| `sgr available <provider>` | model ids of a provider | nothing | no |
| `sgr ping [<project>]` | tiny request to every configured model | nothing | yes |
| `sgr new <project>` | creates the project folder | `project.toml`, `pdfs/` | no |
| `sgr bib <project>` | phase 1: matches PDFs with BibTeX entries | `screening/included.bib`, `screening/bibliography.json`, `generated.bib` | yes (bibmatch) |
| `sgr screen <project> [--open]` | phases 1-2: matching, screening by two raters | `screening/…`, `conflicts.xlsx`, `to_retrieve.csv` | yes |
| `sgr pilot <project> [--included N] [--excluded N] [--seed N] [--force]` | draws a blind stratified sample for the researcher | `pilot.xlsx`, `screening/pilot_sample.json` | no |
| `sgr pilot <project> --evaluate` | compares the researcher's pilot decisions with the raters; estimates sensitivity and missed records | `screening/pilot.json`, `screening/screening.json/.html` | no |
| `sgr build <project>` | phases 1-5: matching, screening, synthesis, review, output | `runs/<date_time>/` | yes, many calls |
| `sgr show <project> [--run NAME] [--open]` | HTML and LaTeX of a run again | `synthesis_matrix.html/.tex` | no |
| `sgr validate <file>` | checks a synthesis_matrix.json | nothing | no |
| `sgr schema [-o FILE]` | prints the JSON schema | file with -o | no |
| `sgr init [--force]` | global configuration | `synthesis-grunge.toml`, `.env.example` | no |

Options of `screen` and `build`: `-q "question"`, `-t "theme"` (repeatable), `--themes-file FILE`,
`--language LANG`, `--workers N`, `--no-cache` (only if the user asks).

Options of `build` only: `--run NAME` (overwrites a run of that name), `-n N` (number of proposed themes),
`--no-screening`, `--no-conversation`, `--no-review`.

Diagnosis: `uv run python scripts/probe_thinking.py <project> <provider>:<model>` sends one screening question with
each "thinking off" switch and reports time, answer, reasoning and valid JSON (see troubleshooting.md).

Tests: `uv run pytest` (fake LLM, no keys needed).
