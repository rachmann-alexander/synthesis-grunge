# Models and troubleshooting

## Roles

Models are set per role in `[models]` of `synthesis-grunge.toml` (or of `project.toml`), as `provider:model`.
`uv run sgr models <project>` shows the result.

| Role | Task |
|---|---|
| `screening`, `screening2` | rater 1 and 2: every record (use models of two different vendors) |
| `screening3` | rater 3, only with `third_rater = true` |
| `bibmatch` | reads DOI and title from PDFs |
| `describe`, `themes`, `cells`, `conversation` | synthesis (fall back to `default`) |
| `review` | checks the matrix against the full texts; use another vendor than the author |
| `revise` | works the review in (falls back to `default`) |
| `fallback` | steps in when a model fails; never for a rater whose fallback is another rater |

## Symptoms

| Symptom | Cause | What to do |
|---|---|---|
| `empty answer (finish_reason='length', N characters of reasoning…)` | a thinking model used up the tokens | find the switch: `uv run python scripts/probe_thinking.py <project> <provider>:<model>`; put the working field into `[providers.<p>.model_extra_body."<model>"]` |
| `no answer after 300 s (ReadTimeout)` | model thinks too long, or server overloaded | same as above; timeouts are retried once only |
| HTTP 429 | too many parallel requests | set `max_concurrent = 2` in `[providers.<p>]` |
| `max_tokens` / `temperature` rejected | newer OpenAI-style models | the client adapts by itself; nothing to do |
| `Unknown provider 'x'` | command started outside the repository | run from the repository root |
| network error `nodename nor servname` | no internet | wait; failed ratings count as conflicts |
| many conflicts | criteria or theme definitions too vague | sharpen `inclusion_criteria`, `exclusion_criteria`, theme `description` with the researcher; then screen again |
| quotes `verified: false` | not in the PDF text (paraphrase, PDF without text layer) | researcher checks in the HTML view |
| decision changed between runs without a reason | prompt changed (criteria, themes, model) | expected; decisions in `conflicts.xlsx` stay |

Known switches on ide3 (Open WebUI): GLM `reasoning_effort = "low"`; Qwen `chat_template_kwargs = { enable_thinking = false }`.

The keys live in `.env` (never read it). If a provider answers 401, ask the user to check the key named in
`api_key_env`.
