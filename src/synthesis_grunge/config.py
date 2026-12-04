"""Configuration following the pattern of paper-grunge.

Precedence (later wins):

1. Built-in defaults (``DEFAULT_MODELS`` and dataclass defaults)
2. ``synthesis-grunge.toml`` in the working directory or ``--config FILE`` (global)
3. ``project.toml`` of the project
4. Environment variables ``SG_MODEL_<ROLE>`` (e.g. ``SG_MODEL_CELLS``)
5. Command line ``--model role=provider:model`` and further options

A model reference has the form ``provider:model``. ``provider`` is a built-in provider or one
defined under ``[providers.<name>]``; this also allows several keys for the same vendor.
API keys come from ``.env`` or the environment.
"""

from __future__ import annotations

import os
import sys
from dataclasses import dataclass, field, fields
from importlib import resources
from pathlib import Path

from dotenv import load_dotenv

if sys.version_info >= (3, 11):
    import tomllib
else:  # pragma: no cover
    import tomli as tomllib

CONFIG_FILENAME = "synthesis-grunge.toml"
ENV_PREFIX = "SG_MODEL_"

ROLES: dict[str, str] = {
    "default": "Fallback for every role without its own entry",
    "bibmatch": "Reads DOI and title of each PDF for the BibTeX matching; generates entries for PDFs without one",
    "screening": "Screening rater 1: copies title and abstract, decides on inclusion",
    "screening2": "Screening rater 2: decides independently of rater 1 (use another model)",
    "screening3": "Screening rater 3: decides when raters 1 and 2 disagree (use a third model)",
    "describe": "Reads the opening pages: bibliographic data, reference, column label, summary",
    "themes": "Determines the themes (rows) and describes each in one sentence",
    "cells": "Reads each source in full and fills its cells",
    "conversation": "Writes the conversation between the sources per theme",
    "review": "Checks the matrix against the full text of each source and gives feedback",
    "revise": "Works the reviewer's feedback into the matrix (without an entry: the default model)",
    "fallback": "Replacement model when a model fails (error or no valid JSON); empty: none",
}

STEP_ROLES = ("bibmatch", "screening", "screening2", "screening3", "describe", "themes", "cells", "conversation", "review", "revise")

DEFAULT_MODELS: dict[str, str] = {
    "default": "anthropic:claude-opus-5-5",
    "describe": "anthropic:claude-sonnet-5-5",
    "bibmatch": "anthropic:claude-sonnet-5-5",
}

PROVIDER_TYPES = {"anthropic", "openai", "xai", "gemini", "openai_compatible"}

TYPE_BASE_URLS: dict[str, str] = {
    "anthropic": "https://api.anthropic.com/v1",
    "openai": "https://api.openai.com/v1",
    "xai": "https://api.x.ai/v1",
    "gemini": "https://generativelanguage.googleapis.com/v1beta/openai",
}

BUILTIN_PROVIDERS: dict[str, dict] = {
    "anthropic": {"type": "anthropic", "api_key_env": "ANTHROPIC_API_KEY"},
    "claude": {"type": "anthropic", "api_key_env": "ANTHROPIC_API_KEY"},
    "openai": {"type": "openai", "api_key_env": "OPENAI_API_KEY"},
    "xai": {"type": "xai", "api_key_env": "XAI_API_KEY"},
    "grok": {"type": "xai", "api_key_env": "XAI_API_KEY"},
    "gemini": {"type": "gemini", "api_key_env": "GEMINI_API_KEY"},
    "google": {"type": "gemini", "api_key_env": "GEMINI_API_KEY"},
    "ollama": {"type": "openai_compatible", "base_url": "http://localhost:11434/v1"},
    "local": {"type": "openai_compatible", "base_url": "http://localhost:11434/v1"},
}


class ConfigError(ValueError):
    pass


def _deep_merge(a: dict, b: dict) -> dict:
    out = dict(a)
    for k, v in b.items():
        out[k] = _deep_merge(out[k], v) if isinstance(v, dict) and isinstance(out.get(k), dict) else v
    return out


@dataclass
class ProviderSpec:
    name: str
    type: str
    api_key_env: str | None = None
    base_url: str | None = None
    extra_body: dict | None = None  # merged into every request body
    max_concurrent: int | None = None  # at most this many requests at the same time (rate limits)
    model_extra_body: dict | None = None  # model name -> extra fields for this model only
    # model name -> text appended to every user prompt, e.g. " /nothink" (not part of the cache key)
    model_prompt_suffix: dict | None = None

    def extra_body_for(self, model: str) -> dict | None:
        """Provider-wide extra_body, merged (nested) with the fields for this model."""
        return _deep_merge(self.extra_body or {}, (self.model_extra_body or {}).get(model) or {}) or None

    @property
    def api_key(self) -> str | None:
        return os.environ.get(self.api_key_env) if self.api_key_env else None

    @property
    def url(self) -> str:
        url = self.base_url or TYPE_BASE_URLS.get(self.type)
        if not url:
            raise ConfigError(f"Provider '{self.name}': base_url is missing")
        return url

    def has_credentials(self) -> bool:
        if not self.api_key_env:
            return self.type == "openai_compatible"
        return bool(self.api_key)


@dataclass
class SynthesisOptions:
    research_question: str = ""
    # a theme is a label, or a table {label = "...", description = "..."}: the description then defines the
    # theme for screening, cells and conversation instead of the one the LLM writes
    themes: list = field(default_factory=list)
    n_themes: int = 6
    language: str = "English"  # language of notes and syntheses written by the LLM
    citation_style: str = "APA 7"


@dataclass
class ReadingOptions:
    max_chars: int = 120_000
    max_quotes: int = 3
    conversation: bool = True
    # A second model checks the matrix against the full texts; the revise model works the feedback in.
    review: bool = True


@dataclass
class RunOptions:
    projects_dir: str = "projects"
    workers: int = 4
    cache: bool = True


@dataclass
class ScreeningOptions:
    enabled: bool = True
    inclusion_criteria: list[str] = field(default_factory=list)
    exclusion_criteria: list[str] = field(default_factory=list)
    uncertain: str = "include"
    include_files: list[str] = field(default_factory=list)
    exclude_files: list[str] = field(default_factory=list)
    pages: int = 2
    raters: int = 2  # 1: one LLM decides; 2: two raters, rater 3 decides conflicts
    third_rater: bool = True  # False: conflicts of raters 1 and 2 count as uncertain (policy "uncertain")


SEARCH_KEYS = {"source", "query", "date_from", "date_to", "searched_on", "filters", "hits",
               "not_retrieved", "not_retrieved_reason", "notes", "bibtex"}


@dataclass
class SearchSource:
    """A search in a database or register (PRISMA checklist items 6 and 7)."""
    source: str
    query: str = ""
    date_from: str = ""
    date_to: str = ""
    searched_on: str = ""
    filters: list[str] = field(default_factory=list)
    hits: int | None = None
    not_retrieved: int = 0  # hits without an available PDF, e.g. for licence reasons
    not_retrieved_reason: str = ""
    notes: str = ""
    # .bib files in pdfs/ exported from this search; their entries are the records of this source
    bibtex: list[str] = field(default_factory=list)

    def as_dict(self) -> dict:
        return {k: getattr(self, k) for k in ("source", "query", "date_from", "date_to", "searched_on", "filters",
                                               "hits", "not_retrieved", "not_retrieved_reason", "notes", "bibtex")}


@dataclass
class ProjectOptions:
    description: str = ""


@dataclass
class LLMOptions:
    temperature: float = 0.0
    max_tokens: int = 8000
    timeout: float = 300.0


@dataclass
class Config:
    synthesis: SynthesisOptions = field(default_factory=SynthesisOptions)
    reading: ReadingOptions = field(default_factory=ReadingOptions)
    run: RunOptions = field(default_factory=RunOptions)
    llm: LLMOptions = field(default_factory=LLMOptions)
    project: ProjectOptions = field(default_factory=ProjectOptions)
    screening: ScreeningOptions = field(default_factory=ScreeningOptions)
    search: list[SearchSource] = field(default_factory=list)
    prompts: dict[str, str] = field(default_factory=dict)  # overrides; the rest comes from data/prompts.toml
    models: dict[str, str] = field(default_factory=lambda: dict(DEFAULT_MODELS))
    providers: dict[str, ProviderSpec] = field(default_factory=dict)
    source: Path | None = None  # global TOML file
    project_dir: Path | None = None
    theme_descriptions: dict = field(default_factory=dict)  # theme label -> description given by the user
    project_source: Path | None = None  # project.toml
    model_origin: dict[str, str] = field(default_factory=dict)  # role -> where the value comes from

    @property
    def sources(self) -> list[str]:
        return [str(p) for p in (self.source, self.project_source) if p]

    def model_ref(self, role: str) -> str | None:
        if role not in ROLES:
            raise ConfigError(f"Unknown role '{role}'. Allowed: {', '.join(ROLES)}")
        if role == "fallback":
            return self.models.get("fallback") or None
        ref = self.models.get(role) or self.models.get("default")
        if not ref:
            raise ConfigError(f"No model for role '{role}' and no default")
        return ref

    def provider(self, name: str) -> ProviderSpec:
        if name in self.providers:
            return self.providers[name]
        if name in BUILTIN_PROVIDERS:
            return ProviderSpec(name=name, **BUILTIN_PROVIDERS[name])
        known = sorted(set(BUILTIN_PROVIDERS) | set(self.providers))
        raise ConfigError(f"Unknown provider '{name}'. Known: {', '.join(known)}")

    def resolve(self, role: str) -> tuple[ProviderSpec, str]:
        provider, model = parse_ref(self.model_ref(role))
        return self.provider(provider), model


def parse_ref(ref: str) -> tuple[str, str]:
    """'provider:model' -> (provider, model). The model may contain colons (qwen3:32b)."""
    provider, sep, model = ref.strip().partition(":")
    if not sep or not provider or not model:
        raise ConfigError(f"Model reference '{ref}' is not of the form provider:model")
    return provider.strip(), model.strip()


def _apply_section(target, data: dict, section: str) -> None:
    allowed = {f.name: f for f in fields(target)}
    for key, value in data.items():
        if key not in allowed:
            raise ConfigError(f"{section}: unknown key '{key}'. Allowed: {', '.join(allowed)}")
        default = getattr(target, key)
        if isinstance(default, bool) and not isinstance(value, bool):
            raise ConfigError(f"{section}: {key} must be true or false")
        if isinstance(default, list) and not isinstance(value, list):
            raise ConfigError(f"{section}: {key} must be a list")
        if isinstance(default, float) and isinstance(value, int) and not isinstance(value, bool):
            value = float(value)
        setattr(target, key, value)


def find_config(explicit: str | Path | None, cwd: Path | None = None) -> Path | None:
    if explicit:
        path = Path(explicit)
        if not path.is_file():
            raise ConfigError(f"Configuration file not found: {path}")
        return path
    candidate = (cwd or Path.cwd()) / CONFIG_FILENAME
    return candidate if candidate.is_file() else None


GLOBAL_SECTIONS = {"synthesis", "screening", "reading", "run", "llm", "models", "providers", "prompts"}
PROJECT_SECTIONS = {"project", "search", "synthesis", "screening", "reading", "llm", "models", "prompts"}


def _apply_file(cfg: Config, path: Path, allowed: set[str], origin: str | None = None) -> None:
    origin = origin or path.name
    try:
        data = tomllib.loads(path.read_text(encoding="utf-8"))
    except tomllib.TOMLDecodeError as e:
        raise ConfigError(f"{path}: {e}") from e
    for key in data:
        if key not in allowed:
            raise ConfigError(f"{origin}: section [{key}] is not allowed here. Allowed: {', '.join(sorted(allowed))}")
    for section in ("project", "synthesis", "screening", "reading", "run", "llm"):
        if section in data:
            _apply_section(getattr(cfg, section), data[section], f"{origin} [{section}]")
    if cfg.screening.uncertain not in ("include", "exclude"):
        raise ConfigError(f"{origin} [screening]: uncertain must be \"include\" or \"exclude\"")
    if cfg.screening.raters not in (1, 2):
        raise ConfigError(f"{origin} [screening]: raters must be 1 or 2")
    if "search" in data:
        cfg.search = _parse_search(data["search"], origin)
    if "prompts" in data:
        from .prompts import check_templates

        if not isinstance(data["prompts"], dict):
            raise ConfigError(f"{origin}: [prompts] must be a table")
        errors = check_templates(data["prompts"], origin)
        if errors:
            raise ConfigError("\n".join(errors))
        cfg.prompts.update(data["prompts"])
    for role, ref in data.get("models", {}).items():
        _set_model(cfg, role, ref, origin)
    for name, spec in data.get("providers", {}).items():
        if not isinstance(spec, dict):
            raise ConfigError(f"[providers.{name}] must be a table")
        extra = set(spec) - {"type", "api_key_env", "base_url", "extra_body", "max_concurrent", "model_extra_body",
                             "model_prompt_suffix"}
        if extra:
            raise ConfigError(f"[providers.{name}] unknown keys: {', '.join(sorted(extra))}")
        ptype = spec.get("type", "openai_compatible")
        if ptype not in PROVIDER_TYPES:
            raise ConfigError(f"[providers.{name}] type '{ptype}' is unknown. Allowed: {', '.join(sorted(PROVIDER_TYPES))}")
        api_key_env = spec.get("api_key_env")
        if api_key_env is None and name in BUILTIN_PROVIDERS:
            api_key_env = BUILTIN_PROVIDERS[name].get("api_key_env")
        extra_body = spec.get("extra_body")
        if extra_body is not None and not isinstance(extra_body, dict):
            raise ConfigError(f"[providers.{name}] extra_body must be a table")
        mc = spec.get("max_concurrent")
        if mc is not None and (not isinstance(mc, int) or isinstance(mc, bool) or mc < 1):
            raise ConfigError(f"[providers.{name}] max_concurrent must be a whole number >= 1")
        meb = spec.get("model_extra_body")
        if meb is not None and (not isinstance(meb, dict) or not all(isinstance(v, dict) for v in meb.values())):
            raise ConfigError(f"[providers.{name}] model_extra_body must be a table of tables, "
                              f'e.g. [providers.{name}.model_extra_body."model-name"]')
        cfg.providers[name] = ProviderSpec(name=name, type=ptype, api_key_env=api_key_env,
                                           base_url=spec.get("base_url"), extra_body=extra_body,
                                           max_concurrent=mc, model_extra_body=meb,
                                           model_prompt_suffix=_suffixes(spec.get("model_prompt_suffix"), name))


def _suffixes(raw, name: str) -> dict | None:
    if raw is None:
        return None
    if not isinstance(raw, dict) or not all(isinstance(v, str) for v in raw.values()):
        raise ConfigError(f'[providers.{name}] model_prompt_suffix must map model names to text, '
                          f'e.g. model_prompt_suffix = {{ "model-name" = " /nothink" }}')
    return raw


def _parse_search(raw, origin: str) -> list[SearchSource]:
    if isinstance(raw, dict):
        raw = [raw]
    if not isinstance(raw, list):
        raise ConfigError(f"{origin}: [[search]] must be a list of tables")
    out = []
    for i, entry in enumerate(raw, start=1):
        if not isinstance(entry, dict):
            raise ConfigError(f"{origin}: [[search]] no. {i} must be a table")
        extra = set(entry) - SEARCH_KEYS
        if extra:
            raise ConfigError(f"{origin}: [[search]] no. {i}: unknown keys {', '.join(sorted(extra))}. "
                              f"Allowed: {', '.join(sorted(SEARCH_KEYS))}")
        if not str(entry.get("source", "")).strip():
            raise ConfigError(f"{origin}: [[search]] no. {i}: source is missing (e.g. \"IEEE Xplore\")")
        filters = entry.get("filters", [])
        if not isinstance(filters, list):
            raise ConfigError(f"{origin}: [[search]] no. {i}: filters must be a list")
        hits = entry.get("hits")
        nr = entry.get("not_retrieved", 0)
        for key, val in (("hits", hits), ("not_retrieved", nr)):
            if val is not None and (not isinstance(val, int) or isinstance(val, bool) or val < 0):
                raise ConfigError(f"{origin}: [[search]] no. {i}: {key} must be a number >= 0")
        if hits is not None and nr > hits:
            raise ConfigError(f"{origin}: [[search]] no. {i}: not_retrieved is larger than hits")
        bibtex = entry.get("bibtex", [])
        if isinstance(bibtex, str):
            bibtex = [bibtex]
        if not isinstance(bibtex, list) or not all(isinstance(b, str) and b.lower().endswith(".bib") for b in bibtex):
            raise ConfigError(f"{origin}: [[search]] no. {i}: bibtex must name .bib files in pdfs/, "
                              'e.g. bibtex = "pedocs.bib"')
        out.append(SearchSource(
            source=str(entry["source"]).strip(),
            query=str(entry.get("query", "")).strip(),
            date_from=str(entry.get("date_from", "")).strip(),
            date_to=str(entry.get("date_to", "")).strip(),
            searched_on=str(entry.get("searched_on", "")).strip(),
            filters=[str(f) for f in filters],
            hits=hits,
            not_retrieved=nr,
            not_retrieved_reason=str(entry.get("not_retrieved_reason", "")).strip(),
            notes=str(entry.get("notes", "")).strip(),
            bibtex=[b.strip() for b in bibtex],
        ))
    return out


def load_config(explicit: str | Path | None = None, model_overrides: list[str] | None = None,
                cwd: Path | None = None, env: dict[str, str] | None = None,
                dotenv: bool = True, project: Path | None = None) -> Config:
    cwd = cwd or Path.cwd()
    if dotenv:
        load_dotenv(cwd / ".env", override=False)
    env = os.environ if env is None else env
    cfg = Config()
    cfg.model_origin = {role: "built-in" for role in DEFAULT_MODELS}

    path = find_config(explicit, cwd)
    if path:
        cfg.source = path
        _apply_file(cfg, path, GLOBAL_SECTIONS)
    if project is not None:
        from .project import PROJECT_FILE

        cfg.project_dir = Path(project)
        ppath = cfg.project_dir / PROJECT_FILE
        if ppath.is_file():
            cfg.project_source = ppath
            _apply_file(cfg, ppath, PROJECT_SECTIONS, origin=f"{cfg.project_dir.name}/{PROJECT_FILE}")

    _split_themes(cfg)
    for role in ROLES:
        value = env.get(ENV_PREFIX + role.upper())
        if value:
            _set_model(cfg, role, value, ENV_PREFIX + role.upper())

    for item in model_overrides or []:
        role, sep, ref = item.partition("=")
        if not sep:
            raise ConfigError(f"--model expects role=provider:model, not '{item}'")
        _set_model(cfg, role.strip(), ref.strip(), "--model")

    for role in ROLES:  # check early, not in the middle of a run
        ref = cfg.model_ref(role)
        if ref:
            cfg.provider(parse_ref(ref)[0])
    from . import prompts

    prompts.configure(cfg.prompts)
    return cfg


def _split_themes(cfg: Config) -> None:
    """themes may hold tables {label, description}: keep the labels in themes, the descriptions apart."""
    labels, descriptions = [], {}
    for item in cfg.synthesis.themes:
        if isinstance(item, str):
            labels.append(item)
        elif isinstance(item, dict) and isinstance(item.get("label"), str) and item["label"].strip():
            if set(item) - {"label", "description"} or not isinstance(item.get("description", ""), str):
                raise ConfigError('[synthesis] themes: a table has the keys label and description (text), '
                                  'e.g. { label = "Type of mobility", description = "How students change ..." }')
            labels.append(item["label"].strip())
            if (item.get("description") or "").strip():
                descriptions[item["label"].strip()] = item["description"].strip()
        else:
            raise ConfigError("[synthesis] themes: each theme is a text or a table { label = ..., description = ... }")
    cfg.synthesis.themes = labels
    cfg.theme_descriptions = descriptions


def _set_model(cfg: Config, role: str, ref: str, origin: str) -> None:
    if role not in ROLES:
        raise ConfigError(f"{origin}: unknown role '{role}'. Allowed: {', '.join(ROLES)}")
    if not isinstance(ref, str):
        raise ConfigError(f"{origin}: model for '{role}' must be a string")
    if ref == "":
        cfg.models.pop(role, None)
        cfg.model_origin.pop(role, None)
        return
    parse_ref(ref)
    cfg.models[role] = ref
    cfg.model_origin[role] = origin


def example_files() -> dict[str, str]:
    from .prompts import default_toml_section

    pkg = resources.files("synthesis_grunge") / "data"
    return {
        CONFIG_FILENAME: (pkg / "synthesis-grunge.example.toml").read_text(encoding="utf-8").rstrip("\n")
        + "\n\n" + default_toml_section(),
        ".env.example": (pkg / "env.example").read_text(encoding="utf-8"),
    }
