# synthesis-grunge – notes for Claude

- Using the tool for a review: follow the skill in `.claude/skills/synthesis-grunge/SKILL.md`
  (start with `uv run sgr status <project>`).
- Never read, print or edit `.env`; it holds the API keys.
- `projects/` holds the researcher's data and is not part of the repository; leave the researcher's own files
  there alone.

## Developing

- Python 3.10, src layout, `uv`. Tests: `uv run pytest` (fake LLM, generated PDFs, no keys).
- Every change to a step, a command or an output file also goes into `docs/workflow.dot` and
  `docs/workflow.puml` (same content) and into `README.md` (command reference, project layout). Render the
  diagram: `dot -Tsvg docs/workflow.dot -o docs/workflow.svg && cp docs/workflow.svg src/synthesis_grunge/data/workflow.svg`.
- Keep the skill (`.claude/skills/synthesis-grunge/`) in step with commands and layout.
- Prompts are part of the cache key: a changed prompt means new LLM answers (and possibly new screening
  decisions). PDF numbers S01... are fixed in `.cache/pdf_ids.json` for that reason.
