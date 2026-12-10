"""Command line: synthesis-grunge (short: sgr)

init | new | list | models | ping | bib | screen | build | show | validate | schema
"""

from __future__ import annotations

import argparse
import json
import logging
import os
import shutil
import sys
import time
from datetime import datetime
from pathlib import Path

from . import bibliography as bibl
from . import screening as scr
from .config import CONFIG_FILENAME, ROLES, ConfigError, Config, example_files, load_config
from .llm import LLMError, build_llm, build_models, cache_dir
from .pipeline import Settings, run
from .prisma_report import write_prisma_html
from .project import (MATRIX_FILE, PDF_DIR, RUN_LOG, RUNS_DIR, STATE_DIR, ProjectError, init_project, latest_matrix,
                      state_dir,
                      list_projects, new_run_dir, pdf_files, require_project, resolve_project)
from .latex_report import write_latex
from . import prompts

PROMPTS_FILE = "prompts.json"
from .report import write_report
from .schema import SCHEMA, validate


def read_themes_file(path_str: str) -> list[str]:
    path = Path(path_str)
    text = path.read_text(encoding="utf-8")
    if path.suffix.lower() == ".json":
        data = json.loads(text)
        items = data.get("themes", data) if isinstance(data, dict) else data
        return [t["label"] if isinstance(t, dict) else str(t) for t in items]
    return [ln.strip().lstrip("-*").strip() for ln in text.splitlines()
            if ln.strip() and not ln.strip().startswith("#")]


def _project_path(args, cfg: Config | None = None) -> Path:
    cfg = cfg or load_config(args.config, dotenv=False)
    return resolve_project(args.project, cfg.run.projects_dir)


def _load(args, project: Path | None = None) -> Config:
    return load_config(args.config, getattr(args, "model", None) or [], project=project)


def _load_for_project(args) -> tuple[Config, Path | None]:
    if not getattr(args, "project", None):
        return _load(args), None
    project = require_project(_project_path(args))
    return _load(args, project), project


def apply_cli_overrides(cfg: Config, args) -> None:
    """The command line wins over all configuration files."""
    if getattr(args, "theme", None) or getattr(args, "themes_file", None):
        themes = list(args.theme or [])
        if args.themes_file:
            themes += read_themes_file(args.themes_file)
        cfg.synthesis.themes = themes
    if getattr(args, "research_question", None) is not None:
        cfg.synthesis.research_question = args.research_question
    if getattr(args, "n_themes", None) is not None:
        cfg.synthesis.n_themes = args.n_themes
    if getattr(args, "language", None):
        cfg.synthesis.language = args.language
    if getattr(args, "workers", None) is not None:
        cfg.run.workers = args.workers
    if getattr(args, "no_cache", False):
        cfg.run.cache = False
    if getattr(args, "no_conversation", False):
        cfg.reading.conversation = False
    if getattr(args, "no_review", False):
        cfg.reading.review = False


# ---------------------------------------------------------------- commands

def cmd_init(args) -> int:
    written = []
    for name, content in example_files().items():
        target = Path(name)
        if target.exists() and not args.force:
            print(f"{name} already exists (--force overwrites it)", file=sys.stderr)
            continue
        target.write_text(content, encoding="utf-8")
        written.append(name)
    for name in written:
        print(f"written: {name}")
    if ".env.example" in written:
        print("Add your keys:  cp .env.example .env")
    return 0


def cmd_new(args) -> int:
    project = init_project(_project_path(args))
    print(f"Project created: {project}")
    print(f"  1. Put the PDFs and the BibTeX export into {project / PDF_DIR}/")
    print(f"  2. Add research question, themes and search to {project / 'project.toml'}")
    print(f"  3. synthesis-grunge build {args.project}")
    return 0


def cmd_list(args) -> int:
    cfg = load_config(args.config, dotenv=False)
    projects = list_projects(cfg.run.projects_dir)
    if not projects:
        print(f"No projects in {cfg.run.projects_dir}/. Create one with: synthesis-grunge new <name>")
        return 0
    print(f"{'Project':<28} {'PDFs':>4} {'Runs':>5}  latest run")
    for p in projects:
        latest = f"{p['latest']} ({p['summary']})" if p["latest"] else "-"
        print(f"{p['name']:<28} {p['pdfs']:>4} {p['runs']:>5}  {latest}")
    return 0


def cmd_status(args) -> int:
    from .status import format_status, project_status

    project = require_project(_project_path(args))
    cfg = _load(args, project)
    st = project_status(project, cfg)
    print(json.dumps(st, ensure_ascii=False, indent=2) if args.json else format_status(st))
    return 0


def cmd_pilot(args) -> int:
    from . import pilot

    project = require_project(_project_path(args))
    sj = project / STATE_DIR / scr.SCREENING_FILE
    if not sj.is_file():
        print(f"No screening yet. Run first: sgr screen {project.name}", file=sys.stderr)
        return 1
    report = json.loads(sj.read_text(encoding="utf-8"))
    try:
        if args.evaluate:
            res = pilot.evaluate(report, project)
            report["human_validation"] = res
            scr.write(report, sj)
            write_prisma_html(sj, project / PDF_DIR)
            for line in pilot.summary_lines(res):
                print(line)
            print(f"Saved in {project / STATE_DIR / pilot.PILOT_RESULT}; the next build reports it in the HTML and "
                  "LaTeX methods.")
        else:
            sample = pilot.draw(report, project, args.included, args.excluded, args.seed, args.force)
            print(f"Pilot sample: {len(sample['records'])} records "
                  f"({sum(1 for r in sample['records'] if r['stratum'] == 'included')} of the "
                  f"{sample['strata']['included']} records the automation included, "
                  f"{sum(1 for r in sample['records'] if r['stratum'] == 'excluded')} of the "
                  f"{sample['strata']['excluded']} it excluded; seed {sample['seed']}).")
            print(f"Decide them in {project / pilot.PILOT_XLSX} (without the ratings of the models), then run: "
                  f"sgr pilot {project.name} --evaluate")
    except pilot.PilotError as e:
        print(f"error: {e}", file=sys.stderr)
        return 1
    return 0


def cmd_models(args) -> int:
    cfg, project = _load_for_project(args)
    print(f"Configuration: {', '.join(cfg.sources) or 'no file, built-in defaults'}")
    for role, desc in ROLES.items():
        if role == "default" and "default" not in cfg.models:
            continue
        ref = cfg.model_ref(role)
        if ref is None:
            print(f"  {role:<13} {'-':<40} {'':<26} no fallback model")
            continue
        spec = cfg.provider(ref.partition(":")[0])
        origin = cfg.model_origin.get(role, "default")
        key = "key ok" if spec.has_credentials() else f"key missing ({spec.api_key_env})"
        print(f"  {role:<13} {ref:<40} {origin:<26} {key}")
        print(f"  {'':<13} {desc}")
    return 0


def cmd_available(args) -> int:
    """Lists the models a provider offers (GET <base_url>/models), e.g. to find the model id."""
    import httpx

    cfg, _ = _load_for_project(args)
    try:
        spec = cfg.provider(args.provider)
        url = spec.url.rstrip("/") + "/models"
    except ConfigError as e:
        print(f"error: {e}", file=sys.stderr)
        return 2
    if spec.type == "anthropic":
        headers = {"x-api-key": spec.api_key or "", "anthropic-version": "2023-06-01"}
    else:
        headers = {"Authorization": f"Bearer {spec.api_key}"} if spec.api_key else {}
    if spec.api_key_env and not spec.api_key:
        print(f"error: {spec.api_key_env} is not set (check .env)", file=sys.stderr)
        return 2
    try:
        r = httpx.get(url, headers=headers, timeout=args.timeout)
        r.raise_for_status()
        data = r.json()
    except (httpx.HTTPError, ValueError) as e:
        print(f"error: {url}: {e}", file=sys.stderr)
        return 1
    items = data.get("data", []) if isinstance(data, dict) else data
    print(f"{len(items)} models at {url}; use as {args.provider}:<id> in [models]")
    for m in sorted(items, key=lambda x: str(x.get("id", ""))):
        name = m.get("name") or m.get("display_name") or ""
        print(f"  {m.get('id')}" + (f"   ({name})" if name and name != m.get("id") else ""))
    return 0


def cmd_ping(args) -> int:
    cfg, _ = _load_for_project(args)
    cfg.llm.timeout = args.timeout
    failed = 0
    seen = set()
    for role in ROLES:
        if role == "default":
            continue
        ref = cfg.model_ref(role)
        if ref is None or ref in seen:
            continue
        seen.add(ref)
        provider, _, model = ref.partition(":")
        try:
            spec = cfg.provider(provider)
            client = build_llm(spec, model, cfg.llm)
            client.retries = 0
            client.max_tokens = 256  # reasoning models also count their thinking
            print(f"testing {ref}  ({spec.url}) …", flush=True)
            t0 = time.monotonic()
            answer = client.complete("Answer with one word.", "Say OK.")
            print(f"ok      {ref}: {answer.strip()[:40]!r} in {time.monotonic() - t0:.1f} s", flush=True)
        except (LLMError, ConfigError) as e:
            failed += 1
            print(f"error   {ref}: {e}", flush=True)
    return 1 if failed else 0


def run_bibliography(cfg: Config, project: Path, llm) -> dict:
    """Matches PDFs with the BibTeX entries in pdfs/*.bib and generated.bib; generates entries for the rest."""
    report = bibl.match(llm, project / PDF_DIR, cfg.run.workers)
    bibl.write(report, project)
    for line in bibl.summary_lines(report):
        print(line)
    print(f"Merged BibTeX file: {project / STATE_DIR / bibl.BIB_FILE}")

    return report


def screening_settings(cfg: Config) -> "scr.ScreeningSettings":
    sc = cfg.screening
    resolved, problems = ({}, [])
    if cfg.project_dir:
        resolved, problems = scr.read_conflict_decisions(cfg.project_dir / STATE_DIR / scr.CONFLICTS_FILE,
                                                         cfg.project_dir / scr.CONFLICTS_XLSX)
    for problem in problems:
        print(f"Warning: {problem}", file=sys.stderr)
    return scr.ScreeningSettings(
        research_question=cfg.synthesis.research_question or None,
        # the screening sees the researcher's definition of a theme, if there is one
        themes=[f"{x} ({cfg.theme_descriptions[x]})" if cfg.theme_descriptions.get(x) else x
                for x in cfg.synthesis.themes],
        inclusion_criteria=list(sc.inclusion_criteria),
        exclusion_criteria=list(sc.exclusion_criteria),
        uncertain=sc.uncertain,
        include_files=list(sc.include_files),
        exclude_files=list(sc.exclude_files),
        pages=sc.pages,
        language=cfg.synthesis.language,
        workers=cfg.run.workers,
        search=[x.as_dict() for x in cfg.search],
        raters=sc.raters,
        resolved=resolved,
    )


def screening_raters(cfg: Config, models: dict) -> list:
    """Rater 1, 2 and 3 for the screening; warns if two raters use the same model."""
    if cfg.screening.raters == 1:
        return [models["screening"]]
    roles = ("screening", "screening2", "screening3") if cfg.screening.third_rater else ("screening", "screening2")
    raters = [models[r] for r in roles]
    refs = [cfg.model_ref(r) for r in roles]
    if len(set(refs)) < len(refs):
        same = ", ".join(f"rater {i + 1} = {r}" for i, r in enumerate(refs))
        print(f"Warning: the screening raters are not independent ({same}). Give each "
              "screening rater its own model in [models].", file=sys.stderr)
    return raters


def run_screening(cfg: Config, project: Path, llm, bib: dict | None) -> dict:
    """llm: one model or the list of raters (screening_raters)."""
    settings = screening_settings(cfg)
    try:
        report = scr.screen(llm, project / PDF_DIR, settings, project.name, bib)
    except ValueError as e:
        raise ConfigError(str(e)) from e
    state = state_dir(project)
    from .pilot import load_result

    pilot_result = load_result(project)
    if pilot_result:
        report["human_validation"] = pilot_result
    scr.write_conflicts(report, state / scr.CONFLICTS_FILE, settings.resolved, project / scr.CONFLICTS_XLSX)
    scr.write(report, state / scr.SCREENING_FILE)
    write_prisma_html(state / scr.SCREENING_FILE, project / PDF_DIR)
    n = scr.write_retrieval_list(report, bib, project / scr.RETRIEVAL_FILE)
    for line in scr.summary_lines(report):
        print(line)
    if n:
        print(f"{n} included records have no PDF yet: {project / scr.RETRIEVAL_FILE}. "
              "Put their PDFs into pdfs/ and run again.")
    return report


def copy_run_pdfs(project: Path, run_dir: Path, files: list[str]) -> Path:
    """Copies the PDFs that go into the synthesis to runs/<run>/pdfs/: a fixed set per run.
    The file fields of the run's included.bib (pdfs/<file>) then point to these copies."""
    target = run_dir / PDF_DIR
    target.mkdir(exist_ok=True)
    for name in files:
        shutil.copy2(project / PDF_DIR / name, target / name)
    return target


def run_pdf_dir(matrix_file: Path, project: Path) -> Path:
    """The run's own PDF copies if there are any, otherwise the project's pdfs/ (older runs)."""
    own = matrix_file.parent / PDF_DIR
    return own if own.is_dir() else project / PDF_DIR


def cmd_bib(args) -> int:
    project = require_project(_project_path(args))
    cfg = _load(args, project)
    apply_cli_overrides(cfg, args)
    if not pdf_files(project):
        print(f"No PDFs in {project / PDF_DIR}/. Put the sources there.", file=sys.stderr)
        return 2
    models = build_models(cfg)
    report = run_bibliography(cfg, project, models["bibmatch"])
    attention = bool(report["unmatched_pdfs"])
    return 1 if attention else 0


def cmd_screen(args) -> int:
    project = require_project(_project_path(args))
    cfg = _load(args, project)
    apply_cli_overrides(cfg, args)
    if not pdf_files(project):
        print(f"No PDFs in {project / PDF_DIR}/. Put the sources there.", file=sys.stderr)
        return 2
    models = build_models(cfg)
    bib = run_bibliography(cfg, project, models["bibmatch"])
    report = run_screening(cfg, project, screening_raters(cfg, models), bib)
    print()
    for r in report["records"]:
        mark = {"included": "IN", "excluded": "OUT", "no_bib_entry": "NOBIB"}.get(r["stage"], "REM")
        if r.get("bibtex_needs_check"):
            mark += "*"
        who = " (manual)" if r.get("decided_by") == "human" else ""
        unsure = " [uncertain]" if r.get("llm_decision") == "uncertain" else ""
        votes = "/".join(x["decision"][:2] for x in r.get("ratings") or [])
        name = r.get("file") or f"[{r.get('bibtex_key')}] {r.get('title') or ''}"
        print(f"{mark:<5} {r.get('id') or '---'}  {name[:62]}{who}{unsure}" + (f"  ({votes})" if votes else ""))
        if r["stage"] != "included" and r.get("reason"):
            print(f"            {r.get('criterion') or ''} {r['reason']}")
    html = project / STATE_DIR / scr.SCREENING_FILE.replace(".json", ".html")
    print(f"\nPRISMA log: {project / STATE_DIR / scr.SCREENING_FILE}")
    print(f"PRISMA flow diagram: {html}")
    if args.open:
        import webbrowser

        webbrowser.open(html.resolve().as_uri())
    open_ = sum(1 for r in report["records"] if r.get("consensus") == "conflict" and r.get("decided_by") != "human")
    if open_:
        print(f"Open conflicts: {open_}; decide them in {project / scr.CONFLICTS_XLSX} (column decision: include "
              "or exclude), then screen again.")
    print("To correct any other decision: [screening] include_files / exclude_files in project.toml, "
          "then screen or build again.")
    return 0


def cmd_build(args) -> int:
    project = require_project(_project_path(args))
    cfg = _load(args, project)
    apply_cli_overrides(cfg, args)
    pdfs = pdf_files(project)
    if not pdfs:
        print(f"No PDFs in {project / PDF_DIR}/. Put the sources there.", file=sys.stderr)
        return 2
    models = build_models(cfg)
    started = datetime.now().astimezone()
    t0 = time.monotonic()

    print("BibTeX matching:")
    bib = run_bibliography(cfg, project, models["bibmatch"])
    files = list(bibl.files_and_keys(bib))
    if not files:
        print("No PDF has a BibTeX entry (all without text?); no synthesis. See bibliography.json.", file=sys.stderr)
        return 1

    report = None
    can_screen = bool(cfg.synthesis.research_question or cfg.synthesis.themes or cfg.screening.inclusion_criteria)
    if cfg.screening.enabled and not args.no_screening and not can_screen:
        print("Note: screening skipped because research question, themes and inclusion criteria are missing.",
              file=sys.stderr)
    if cfg.screening.enabled and not args.no_screening and can_screen:
        print("Screening (title and abstract):")
        report = run_screening(cfg, project, screening_raters(cfg, models), bib)
        files = report["included_files"]
        if not files:
            print("The screening included no PDF; no synthesis. See screening/screening.json.", file=sys.stderr)
            return 1
    run_dir = new_run_dir(project, args.run)
    if report:
        scr.write(report, run_dir / scr.PRISMA_FILE)
    shutil.copy(project / STATE_DIR / bibl.BIB_FILE, run_dir / bibl.BIB_FILE)
    shutil.copy(project / STATE_DIR / bibl.REPORT_FILE, run_dir / bibl.REPORT_FILE)
    copied = copy_run_pdfs(project, run_dir, files)
    print(f"Run {run_dir.name}: synthesis of {len(files)} of {len(pdfs)} PDFs; copied to {copied}")

    keys = bibl.files_and_keys(bib)
    result = run(models, project / PDF_DIR, Settings.from_config(cfg), files=files, bib_keys=keys)
    result["project"] = {"name": project.name, "description": cfg.project.description, "run": run_dir.name}
    if bib:
        result["bibliography"] = {
            "included_bib": bibl.BIB_FILE,
            "generated_bib": bibl.GENERATED_FILE,
            "bib_files": bib["bib_files"],
            "entries_total": bib["entries_total"],
            "matched": bibl.match_counts(bib)["export"],
            # only the PDFs of this synthesis: unchecked generated entries of other PDFs do not matter here
            "generated": [{"file": g["file"], "key": g["key"], "title": g["title"], "needs_check": g["needs_check"]}
                          for g in bib["generated"] if g["file"] in set(files)],
            "unmatched_pdfs": [{"file": p["file"], "reason": p["reason"]} for p in bib["unmatched_pdfs"]],
            # entries that passed the screening but have no PDF yet (to_retrieve.csv)
            "unmatched_entries": [{"key": r["bibtex_key"], "title": r.get("title") or "", "doi": r.get("doi")}
                                  for r in (report or {}).get("records", [])
                                  if r["stage"] == "included" and not r.get("file")],
        }
        checks = bibl.checks_for(bib, files)
        if checks:
            print(f"{len(checks)} sources of this synthesis have an unchecked generated BibTeX entry "
                  f"({project / bibl.GENERATED_FILE}): " + ", ".join(g["key"] for g in checks))
    if report:
        f = report["flow"]
        result["screening"] = {
            "prisma_file": scr.PRISMA_FILE,
            "records_identified": sum(f["identification"]["records_identified"].values()),
            "records_screened": f["screening"]["records_screened"],
            "excluded": len(report["excluded_files"]),
            "included": f["included"]["studies"],
            "model": report["selection_process"]["automation_tool"],
            "raters": len(report["selection_process"]["raters"]),
        }
    result["generator"]["config_files"] = cfg.sources
    errors = validate(result)

    out = run_dir / MATRIX_FILE
    out.write_text(json.dumps(result, ensure_ascii=False, indent=2), encoding="utf-8")
    log = {
        "project": project.name,
        "run": run_dir.name,
        "started": started.isoformat(timespec="seconds"),
        "duration_s": round(time.monotonic() - t0, 1),
        "config_files": cfg.sources,
        "models": result["generator"]["models"],
        "settings": result["generator"]["settings"],
        "research_question": result["research_question"],
        "themes": [t["label"] for t in result["themes"]],
        "pdfs": [p.name for p in pdfs],
        "bibliography": result.get("bibliography"),
        "screening": result.get("screening"),
        "synthesized_pdfs": files if files is not None else [p.name for p in pdfs],
        "cache": str(cache_dir(cfg)) if cfg.run.cache else None,
        "warnings": result["warnings"],
        "schema_errors": errors,
    }
    log["prompts"] = prompts.fingerprints()
    (run_dir / RUN_LOG).write_text(json.dumps(log, ensure_ascii=False, indent=2), encoding="utf-8")
    # the prompt texts of this run, frozen with it (versions: see run.json "prompts")
    (run_dir / PROMPTS_FILE).write_text(json.dumps(prompts.archive(), ensure_ascii=False, indent=2), encoding="utf-8")

    print(f"Synthesis matrix written: {out}  "
          f"({len(result['themes'])} themes x {len(result['sources'])} sources, {log['duration_s']} s)")
    try:
        html = write_report(out, run_pdf_dir(out, project), project / PDF_DIR)
        print(f"View: {html}  (open with: synthesis-grunge show {args.project} --open)")
    except Exception as e:  # the view must not break the run
        print(f"Note: HTML view not written: {e}", file=sys.stderr)
    try:
        tex_file = write_latex(out)
        print(f"LaTeX: {tex_file}  (lualatex, bibtex, lualatex, lualatex)")
    except Exception as e:
        print(f"Note: LaTeX file not written: {e}", file=sys.stderr)
    for w in result["warnings"]:
        print(f"Note: {w}", file=sys.stderr)
    if errors:
        print("Schema errors:\n  " + "\n  ".join(errors), file=sys.stderr)
        return 1
    return 0


def cmd_show(args) -> int:
    project = require_project(_project_path(args))
    if args.run:
        matrix = project / RUNS_DIR / args.run / MATRIX_FILE
        if not matrix.is_file():
            raise ProjectError(f"No result in {matrix.parent}")
    else:
        matrix = latest_matrix(project)
        if matrix is None:
            raise ProjectError(f"{project.name} has no run yet. Start one with: synthesis-grunge build {args.project}")
    html = write_report(matrix, run_pdf_dir(matrix, project), project / PDF_DIR)
    print(f"View: {html}")
    print(f"LaTeX: {write_latex(matrix)}")
    if args.open:
        import webbrowser

        webbrowser.open(html.resolve().as_uri())
    return 0


def cmd_validate(args) -> int:
    data = json.loads(Path(args.file).read_text(encoding="utf-8"))
    errors = validate(data)
    if errors:
        print("\n".join(errors))
        return 1
    print("valid")
    return 0


def cmd_schema(args) -> int:
    text = json.dumps(SCHEMA, ensure_ascii=False, indent=2)
    if args.output:
        Path(args.output).write_text(text, encoding="utf-8")
    else:
        print(text)
    return 0


# ---------------------------------------------------------------- parser

def _add_config_args(p: argparse.ArgumentParser, models: bool = True) -> None:
    p.add_argument("-c", "--config", help="global TOML file (default: ./synthesis-grunge.toml)")
    if models:
        p.add_argument("-m", "--model", action="append", metavar="ROLE=PROVIDER:MODEL",
                       help=f"override the model of a role; roles: {', '.join(ROLES)}")


PROJECT_HELP = "project name (in projects/) or path to the project folder"


def _add_overrides(p: argparse.ArgumentParser) -> None:
    p.add_argument("-q", "--research-question")
    p.add_argument("-t", "--theme", action="append", help="set a theme (repeatable); replaces the themes of project.toml")
    p.add_argument("--themes-file", help="themes from .txt (one line per theme) or .json")
    p.add_argument("--language", help="language of notes and syntheses")
    p.add_argument("--workers", type=int)
    p.add_argument("--no-cache", action="store_true")


def build_parser() -> argparse.ArgumentParser:
    p = argparse.ArgumentParser(prog="synthesis-grunge",
                                description="Synthesis matrix (themes x sources) from PDFs with LLMs, output as JSON.")
    p.add_argument("-v", "--verbose", action="store_true")
    sub = p.add_subparsers(dest="command", required=True)

    i = sub.add_parser("init", help="create synthesis-grunge.toml and .env.example")
    i.add_argument("--force", action="store_true")
    i.set_defaults(func=cmd_init)

    n = sub.add_parser("new", help="create a project folder")
    _add_config_args(n, models=False)
    n.add_argument("project", help=PROJECT_HELP)
    n.set_defaults(func=cmd_new)

    ls = sub.add_parser("list", help="projects with PDFs, runs and latest result")
    _add_config_args(ls, models=False)
    ls.set_defaults(func=cmd_list)

    pl = sub.add_parser("pilot", help="check the screening against your own decisions on a random sample")
    _add_config_args(pl, models=False)
    pl.add_argument("project", help=PROJECT_HELP)
    pl.add_argument("--evaluate", action="store_true", help="compare your decisions in pilot.xlsx with the screening")
    pl.add_argument("--included", type=int, default=30, metavar="N",
                    help="records drawn from those the automation included (default 30)")
    pl.add_argument("--excluded", type=int, default=70, metavar="N",
                    help="records drawn from those the automation excluded (default 70)")
    pl.add_argument("--seed", type=int, default=1, help="random seed, for a reproducible sample (default 1)")
    pl.add_argument("--force", action="store_true", help="draw a new sample even if pilot.xlsx exists")
    pl.set_defaults(func=cmd_pilot)

    st = sub.add_parser("status", help="where a project stands and what to do next (reads files only)")
    _add_config_args(st, models=False)
    st.add_argument("project", help=PROJECT_HELP)
    st.add_argument("--json", action="store_true", help="machine-readable output")
    st.set_defaults(func=cmd_status)

    m = sub.add_parser("models", help="show which role uses which model")
    _add_config_args(m)
    m.add_argument("project", nargs="?", help=PROJECT_HELP + " (uses its project.toml)")
    m.set_defaults(func=cmd_models)

    pa = sub.add_parser("available", help="list the models a provider offers (to find the model id)")
    _add_config_args(pa)
    pa.add_argument("provider", help="name of the provider, e.g. kiconnect")
    pa.add_argument("--timeout", type=float, default=30)
    pa.set_defaults(func=cmd_available, project=None)
    pg = sub.add_parser("ping", help="send a tiny request to every configured model")
    _add_config_args(pg)
    pg.add_argument("project", nargs="?", help=PROJECT_HELP)
    pg.add_argument("--timeout", type=float, default=60, help="seconds per model (default 60)")
    pg.set_defaults(func=cmd_ping)

    bb = sub.add_parser("bib", help="match PDFs with the BibTeX files in pdfs/; writes included.bib")
    _add_config_args(bb)
    bb.add_argument("project", help=PROJECT_HELP)
    bb.add_argument("--workers", type=int)
    bb.add_argument("--no-cache", action="store_true")
    bb.set_defaults(func=cmd_bib)

    sc = sub.add_parser("screen", help="BibTeX matching and title/abstract screening (PRISMA); writes screening.json")
    _add_config_args(sc)
    sc.add_argument("project", help=PROJECT_HELP)
    _add_overrides(sc)
    sc.add_argument("--open", action="store_true", help="open the PRISMA flow diagram in the browser")
    sc.set_defaults(func=cmd_screen)

    b = sub.add_parser("build", help="start a new run (BibTeX matching, screening, synthesis)")
    _add_config_args(b)
    b.add_argument("project", help=PROJECT_HELP)
    b.add_argument("--run", help="name of the run folder instead of date_time (an existing run is overwritten)")
    _add_overrides(b)
    b.add_argument("-n", "--n-themes", type=int)
    b.add_argument("--no-conversation", action="store_true")
    b.add_argument("--no-review", action="store_true",
                   help="no review of the matrix against the full texts (and no revision)")
    b.add_argument("--no-screening", action="store_true", help="skip the screening")
    b.set_defaults(func=cmd_build)

    sh = sub.add_parser("show", help="write the HTML view (matrix and PRISMA flow diagram)")
    _add_config_args(sh, models=False)
    sh.add_argument("project", help=PROJECT_HELP)
    sh.add_argument("--run", help="run folder (default: latest run with a result)")
    sh.add_argument("--open", action="store_true", help="open in the browser")
    sh.set_defaults(func=cmd_show)

    v = sub.add_parser("validate", help="validate a JSON file against the schema")
    v.add_argument("file")
    v.set_defaults(func=cmd_validate)

    s = sub.add_parser("schema", help="print the JSON schema")
    s.add_argument("-o", "--output")
    s.set_defaults(func=cmd_schema)
    return p


def _go_to_base_dir(args) -> None:
    """Started inside a project or run folder? Then work from the nearest parent folder with
    synthesis-grunge.toml, so that configuration, .env and projects/ are found."""
    if getattr(args, "config", None) or getattr(args, "func", None) is cmd_init:
        return
    cwd = Path.cwd()
    if (cwd / CONFIG_FILENAME).is_file():
        return
    for parent in cwd.parents:
        if (parent / CONFIG_FILENAME).is_file():
            os.chdir(parent)
            print(f"Working in {parent} (found {CONFIG_FILENAME} there)", file=sys.stderr)
            return


def main(argv: list[str] | None = None) -> int:
    args = build_parser().parse_args(argv)
    logging.basicConfig(level=logging.INFO if args.verbose else logging.WARNING,
                        format="%(asctime)s %(levelname)s %(message)s")
    # pypdf reports every font without fontTools, httpx every request; both hide the progress.
    logging.getLogger("pypdf").setLevel(logging.ERROR)
    logging.getLogger("httpx").setLevel(logging.WARNING)
    _go_to_base_dir(args)
    try:
        return args.func(args)
    except (ConfigError, LLMError, ProjectError) as e:
        print(f"Error: {e}", file=sys.stderr)
        return 2
