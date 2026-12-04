"""Project folders: every synthesis has its own, separate data.

    projects/<name>/
      project.toml            settings for this project only
      pdfs/                   the sources (PDFs and BibTeX exports)
      included.bib            all BibTeX entries, matched ones with a file field
      runs/<date_time>/       one folder per run
        synthesis_matrix.json
        synthesis_matrix.html matrix and PRISMA flow diagram
        run.json              log: models, settings, duration, warnings
      .cache/                 LLM answers of this project
"""

from __future__ import annotations

import json
from datetime import datetime
from importlib import resources
from pathlib import Path

PROJECT_FILE = "project.toml"
PDF_DIR = "pdfs"
RUNS_DIR = "runs"
CACHE_DIR = ".cache"
STATE_DIR = "screening"  # current state of BibTeX matching and screening, written by bib and screen

# Layout of a project: on top only what you edit or act on; everything the program derives is below.
#   project.toml, pdfs/          you: settings, sources and BibTeX exports
#   generated.bib                you: check the generated entries
#   conflicts.xlsx               you: decide the conflicts of the raters
#   to_retrieve.csv              you: fetch these PDFs into pdfs/
#   screening/                   program: screening.json/.html, included.bib, bibliography.json, conflicts.csv
#   runs/<run>/                  program: one folder per build, unchanged afterwards
#   .cache/                      program: LLM answers, pdf_ids.json (the numbers S01 ... of the PDFs)
_MOVED = {"screening.json": STATE_DIR, "screening.html": STATE_DIR, "included.bib": STATE_DIR,
          "bibliography.json": STATE_DIR, "conflicts.csv": STATE_DIR,
          "pdf_ids.json": CACHE_DIR, "probe_thinking.json": CACHE_DIR}
MATRIX_FILE = "synthesis_matrix.json"
RUN_LOG = "run.json"


class ProjectError(ValueError):
    pass


def resolve_project(arg: str, projects_dir: str | Path) -> Path:
    """'demo' -> projects/demo; a path with / or an existing folder is used as it is."""
    path = Path(arg)
    if path.is_dir() or len(path.parts) > 1:
        return path
    return Path(projects_dir) / arg


def require_project(path: Path) -> Path:
    if not (path / PROJECT_FILE).is_file():
        hint = f"synthesis-grunge new {path.name}" if len(path.parts) <= 2 else f"synthesis-grunge new {path}"
        raise ProjectError(f"No project in {path} ({PROJECT_FILE} is missing). Create one with: {hint}")
    migrate_layout(path)
    return path


def state_dir(project: Path) -> Path:
    folder = project / STATE_DIR
    folder.mkdir(exist_ok=True)
    return folder


def migrate_layout(project: Path) -> list[str]:
    """Moves files of the older layout (everything on top) to screening/ and .cache/. Returns what moved."""
    moved = []
    for name, folder in _MOVED.items():
        old, new = project / name, project / folder / name
        if old.is_file() and not new.exists():
            new.parent.mkdir(exist_ok=True)
            old.replace(new)
            moved.append(f"{name} -> {folder}/")
    if moved:
        import sys

        print(f"{project.name}: moved to the new layout: " + ", ".join(moved), file=sys.stderr)
    return moved


def init_project(path: Path) -> Path:
    if (path / PROJECT_FILE).exists():
        raise ProjectError(f"Project already exists: {path}")
    (path / PDF_DIR).mkdir(parents=True, exist_ok=True)
    (path / RUNS_DIR).mkdir(exist_ok=True)
    template = (resources.files("synthesis_grunge") / "data" / "project.example.toml").read_text(encoding="utf-8")
    (path / PROJECT_FILE).write_text(template, encoding="utf-8")
    return path


def pdf_files(project: Path) -> list[Path]:
    folder = project / PDF_DIR
    if not folder.is_dir():
        return []
    return sorted(p for p in folder.iterdir() if p.suffix.lower() == ".pdf")


def new_run_dir(project: Path, name: str | None = None, now: datetime | None = None) -> Path:
    runs = project / RUNS_DIR
    runs.mkdir(parents=True, exist_ok=True)
    if name:
        run = runs / name
        run.mkdir(exist_ok=True)  # named run: gets overwritten
        return run
    stamp = (now or datetime.now()).strftime("%Y-%m-%d_%H%M")
    run, n = runs / stamp, 2
    while run.exists():
        run, n = runs / f"{stamp}_{n}", n + 1
    run.mkdir()
    return run


def runs_of(project: Path) -> list[Path]:
    folder = project / RUNS_DIR
    if not folder.is_dir():
        return []
    return sorted((p for p in folder.iterdir() if p.is_dir()), key=lambda p: (p / RUN_LOG).stat().st_mtime
                  if (p / RUN_LOG).exists() else p.stat().st_mtime)


def latest_matrix(project: Path) -> Path | None:
    for run in reversed(runs_of(project)):
        if (run / MATRIX_FILE).is_file():
            return run / MATRIX_FILE
    return None


def list_projects(projects_dir: str | Path) -> list[dict]:
    root = Path(projects_dir)
    if not root.is_dir():
        return []
    out = []
    for p in sorted(root.iterdir()):
        if not (p / PROJECT_FILE).is_file():
            continue
        latest = latest_matrix(p)
        summary = None
        if latest:
            try:
                data = json.loads(latest.read_text(encoding="utf-8"))
                summary = f"{len(data['themes'])} themes x {len(data['sources'])} sources"
            except (OSError, ValueError, KeyError):
                summary = "unreadable"
        out.append({"name": p.name, "path": p, "pdfs": len(pdf_files(p)), "runs": len(runs_of(p)),
                    "latest": latest.parent.name if latest else None, "summary": summary})
    return out
