"""Configuration tests: precedence defaults < TOML < environment < command line."""

from __future__ import annotations

import json
from pathlib import Path

import pytest

from synthesis_grunge import cli
from synthesis_grunge.config import (CONFIG_FILENAME, ConfigError, example_files, load_config, parse_ref)
from synthesis_grunge.llm import AnthropicLLM, CachedLLM, OpenAICompatibleLLM, build_models

TOML = """
[synthesis]
research_question = "How does X work?"
themes = ["Trust", "Assessment"]
language = "English"

[run]
workers = 2
cache = false

[models]
cells = "ide3:qwen3:32b"
conversation = "openai:gpt-test"

[providers.ide3]
type = "openai_compatible"
base_url = "https://ai.example.org/v1"
api_key_env = "IDE3_API_KEY"
"""


def write(tmp_path: Path, text: str = TOML) -> Path:
    path = tmp_path / CONFIG_FILENAME
    path.write_text(text, encoding="utf-8")
    return path


def test_defaults_without_file(tmp_path: Path):
    cfg = load_config(cwd=tmp_path, env={}, dotenv=False)
    assert cfg.source is None
    assert cfg.model_ref("cells") == "anthropic:claude-opus-5-5"
    assert cfg.model_ref("describe") == "anthropic:claude-sonnet-5-5"


def test_toml_is_found_in_cwd(tmp_path: Path):
    write(tmp_path)
    cfg = load_config(cwd=tmp_path, env={}, dotenv=False)
    assert cfg.synthesis.themes == ["Trust", "Assessment"]
    assert cfg.run.workers == 2 and cfg.run.cache is False
    spec, model = cfg.resolve("cells")
    assert (spec.name, spec.type, spec.url, model) == ("ide3", "openai_compatible", "https://ai.example.org/v1", "qwen3:32b")
    assert cfg.model_ref("themes") == "anthropic:claude-opus-5-5"  # falls back to default


def test_env_beats_toml_and_cli_beats_env(tmp_path: Path):
    write(tmp_path)
    env = {"SG_MODEL_CELLS": "gemini:gem-x", "SG_MODEL_THEMES": "xai:grok-x"}
    cfg = load_config(cwd=tmp_path, env=env, dotenv=False, model_overrides=["cells=anthropic:claude-x"])
    assert cfg.model_ref("cells") == "anthropic:claude-x"
    assert cfg.model_origin["cells"] == "--model"
    assert cfg.model_ref("themes") == "xai:grok-x"
    assert cfg.model_origin["themes"] == "SG_MODEL_THEMES"


@pytest.mark.parametrize("text,msg", [
    ("[synthesis]\nthemse = []\n", "unknown key"),
    ("[modells]\n", "not allowed"),
    ("[models]\ncells = \"nowhere:x\"\n", "Unknown provider"),
    ("[models]\nreading = \"openai:x\"\n", "unknown role"),
    ("[models]\ncells = \"no-colon\"\n", "provider:model"),
    ("[providers.x]\ntype = \"foo\"\n", "type 'foo'"),
    ("[reading]\nconversation = \"yes\"\n", "true or false"),
])
def test_invalid_config_is_rejected(tmp_path: Path, text: str, msg: str):
    write(tmp_path, text)
    with pytest.raises(ConfigError, match=msg):
        load_config(cwd=tmp_path, env={}, dotenv=False)


def test_parse_ref_keeps_colons_in_model():
    assert parse_ref("ollama:qwen3:32b") == ("ollama", "qwen3:32b")


def test_build_models_shares_clients_and_checks_keys(tmp_path: Path, monkeypatch):
    write(tmp_path, TOML.replace("cache = false", "cache = true"))
    monkeypatch.setenv("ANTHROPIC_API_KEY", "a")
    monkeypatch.setenv("OPENAI_API_KEY", "o")
    monkeypatch.setenv("IDE3_API_KEY", "i")
    cfg = load_config(cwd=tmp_path, dotenv=False, project=tmp_path / "projects" / "p1")
    models = build_models(cfg)
    assert models["describe"].name == "anthropic:claude-sonnet-5-5"
    assert isinstance(models["themes"], CachedLLM) and isinstance(models["themes"].inner, AnthropicLLM)
    assert isinstance(models["cells"].inner, OpenAICompatibleLLM)
    assert models["cells"].name == "ide3:qwen3:32b"
    assert models["cells"].cache_dir == tmp_path / "projects" / "p1" / ".cache"

    monkeypatch.delenv("OPENAI_API_KEY")
    with pytest.raises(Exception, match="OPENAI_API_KEY"):
        build_models(cfg)


def test_example_config_is_valid_and_in_sync(tmp_path: Path):
    files = example_files()
    write(tmp_path, files[CONFIG_FILENAME])
    cfg = load_config(cwd=tmp_path, env={}, dotenv=False)
    assert cfg.synthesis.language == "English"
    root = Path(__file__).resolve().parents[1]
    assert (root / "synthesis-grunge.example.toml").read_text(encoding="utf-8") == files[CONFIG_FILENAME]
    assert (root / ".env.example").read_text(encoding="utf-8") == files[".env.example"]




def test_fallback_role_and_extra_body(tmp_path: Path, monkeypatch):
    from synthesis_grunge.llm import FallbackLLM, complete_json
    import synthesis_grunge.llm as llm_mod

    cfg = load_config(cwd=tmp_path, env={}, dotenv=False)
    assert cfg.model_ref("fallback") is None  # no fallback to default

    write(tmp_path, TOML.replace('[providers.ide3]', '[providers.ide3]\nextra_body = { chat_template_kwargs = { enable_thinking = false } }')
          .replace('conversation = "openai:gpt-test"', 'conversation = "openai:gpt-test"\nfallback = "ide3:glm"'))
    monkeypatch.setenv("ANTHROPIC_API_KEY", "a")
    monkeypatch.setenv("OPENAI_API_KEY", "o")
    monkeypatch.setenv("IDE3_API_KEY", "i")
    cfg = load_config(cwd=tmp_path, dotenv=False)
    models = build_models(cfg)
    assert isinstance(models["themes"], FallbackLLM)
    assert models["cells"] is not models["themes"]
    assert models["themes"].fallback.name == "ide3:glm"

    bodies = []

    class Resp:
        def __init__(self, status, data):
            self.status_code, self._data, self.text = status, data, json.dumps(data)

        def json(self):
            return self._data

    def fake_post(url, headers, json, timeout):
        bodies.append(json)
        if json["model"] == "qwen3:32b":
            return Resp(400, {"error": "broken"})
        return Resp(200, {"choices": [{"message": {"content": '{"ok": true}'}}]})

    monkeypatch.setattr(llm_mod.httpx, "post", fake_post)
    data = complete_json(models["cells"], "s", "u")  # cells = ide3:qwen3:32b fails -> glm
    assert data == {"ok": True}
    assert models["cells"].used == 1
    assert bodies[0]["chat_template_kwargs"] == {"enable_thinking": False}
    assert [b["model"] for b in bodies] == ["qwen3:32b", "glm"]


def test_fallback_on_invalid_json():
    from synthesis_grunge.llm import FallbackLLM, complete_json

    class Bad:
        name = "bad"

        def complete(self, s, u):
            return "no json"

    class Good:
        name = "good"

        def complete(self, s, u):
            return '{"a": 1}'

    f = FallbackLLM(Bad(), Good())
    assert complete_json(f, "s", "u") == {"a": 1} and f.used == 1



def test_prompts_from_config(tmp_path: Path):
    from synthesis_grunge import prompts

    write(tmp_path, '[prompts]\ndescribe = "Read {{filename}} and answer in {{language}}."\n')
    load_config(cwd=tmp_path, env={}, dotenv=False)
    assert prompts.describe_source("S01", "a.pdf", "EX", "APA", "English") == "Read a.pdf and answer in English."
    assert "Step 3 of building" in prompts.fill_cells("S01", "X", [], "C", 1, 1, "English", 3)  # default

    project = tmp_path / "projects" / "p"
    project.mkdir(parents=True)
    (project / "project.toml").write_text('[prompts]\nsystem = "Project system"\n', encoding="utf-8")
    load_config(cwd=tmp_path, env={}, dotenv=False, project=project)
    assert prompts.system() == "Project system" and prompts.SYSTEM == "Project system"
    assert prompts.describe_source("S01", "a.pdf", "EX", "APA", "English").startswith("Read a.pdf")

    load_config(cwd=tmp_path / "empty", env={}, dotenv=False)  # without file: defaults
    assert prompts.system().startswith("You are a meticulous")


@pytest.mark.parametrize("text,msg", [
    ('[prompts]\ndescribe = "{{nosuchthing}}"\n', "unknown placeholders nosuchthing"),
    ('[prompts]\nfoo = "x"\n', "unknown prompt"),
    ('[prompts]\ncells = 3\n', "must be a text"),
])
def test_invalid_prompts(tmp_path: Path, text: str, msg: str):
    write(tmp_path, text)
    with pytest.raises(ConfigError, match=msg):
        load_config(cwd=tmp_path, env={}, dotenv=False)


def test_init_config_contains_all_prompts(tmp_path: Path):
    from synthesis_grunge.prompts import VARIABLES

    write(tmp_path, example_files()[CONFIG_FILENAME])
    cfg = load_config(cwd=tmp_path, env={}, dotenv=False)
    assert set(cfg.prompts) == set(VARIABLES)


def test_available_lists_models_of_a_provider(tmp_path, monkeypatch, capsys):
    import httpx
    from synthesis_grunge import cli
    monkeypatch.chdir(tmp_path)
    (tmp_path / "synthesis-grunge.toml").write_text(
        '[providers.kiconnect]\ntype = "openai_compatible"\nbase_url = "https://chat.example.org/api/v1"\n'
        'api_key_env = "KICONNECT_API_KEY"\n', encoding="utf-8")
    seen = {}

    class Resp:
        def raise_for_status(self):
            pass

        def json(self):
            return {"data": [{"id": "mistral-instruct", "name": "Mistral Instruct"}, {"id": "670ee0ee", "name": "ChatGPT"}]}

    def fake_get(url, headers, timeout):
        seen.update(url=url, auth=headers.get("Authorization"))
        return Resp()

    monkeypatch.setattr(httpx, "get", fake_get)
    monkeypatch.delenv("KICONNECT_API_KEY", raising=False)
    assert cli.main(["available", "kiconnect"]) == 2
    assert "KICONNECT_API_KEY is not set" in capsys.readouterr().err
    monkeypatch.setenv("KICONNECT_API_KEY", "secret")
    assert cli.main(["available", "kiconnect"]) == 0
    out = capsys.readouterr().out
    assert seen == {"url": "https://chat.example.org/api/v1/models", "auth": "Bearer secret"}
    assert "670ee0ee   (ChatGPT)" in out and "mistral-instruct   (Mistral Instruct)" in out
    assert cli.main(["available", "nosuch"]) == 2


def test_cli_finds_configuration_in_parent_folder(tmp_path, monkeypatch, capsys):
    from synthesis_grunge import cli
    (tmp_path / "synthesis-grunge.toml").write_text(
        '[providers.kiconnect]\ntype = "openai_compatible"\nbase_url = "https://x.org/v1"\n', encoding="utf-8")
    run = tmp_path / "projects" / "alpha" / "runs" / "r1"
    run.mkdir(parents=True)
    monkeypatch.chdir(run)
    assert cli.main(["models"]) == 0
    assert "Working in" in capsys.readouterr().err
    from pathlib import Path
    assert Path.cwd() == tmp_path


def test_openai_client_adapts_to_reasoning_models(monkeypatch):
    import httpx
    from synthesis_grunge.llm import OpenAICompatibleLLM
    bodies = []

    class R:
        def __init__(self, status, payload):
            self.status_code, self._p = status, payload
            self.text = json.dumps(payload)

        def json(self):
            return self._p

    def post(url, headers, json, timeout):
        bodies.append(dict(json))
        if "max_tokens" in json:
            return R(400, {"error": {"message": "Unsupported parameter: 'max_tokens' is not supported with this model. "
                                                "Use 'max_completion_tokens' instead."}})
        if "temperature" in json:
            return R(400, {"error": {"message": "Unsupported value: 'temperature' does not support 0.0 with this model."}})
        return R(200, {"choices": [{"message": {"content": "OK"}}]})

    monkeypatch.setattr(httpx, "post", post)
    llm = OpenAICompatibleLLM("kiconnect", "ChatGPT", "k", "https://x.org/v1", retries=0)
    assert llm.complete("s", "u") == "OK"
    assert [sorted(k for k in b if k not in ("model", "messages")) for b in bodies] == [
        ["max_tokens", "temperature"], ["max_completion_tokens", "temperature"], ["max_completion_tokens"]]
    bodies.clear()
    assert llm.complete("s", "u") == "OK" and len(bodies) == 1  # remembered


def test_adaptation_is_safe_for_parallel_requests():
    from synthesis_grunge.llm import OpenAICompatibleLLM
    llm = OpenAICompatibleLLM("kiconnect", "ChatGPT", "k", "https://x.org/v1")
    err = "HTTP 400: Unsupported parameter: 'max_tokens' ... Use 'max_completion_tokens' instead."
    assert llm._adapt(err, "max_tokens", True) is True  # first request adapts
    assert llm._adapt(err, "max_tokens", True) is True  # a parallel request that also sent max_tokens retries
    assert llm._adapt(err, "max_completion_tokens", True) is False  # nothing left to change


def test_max_concurrent_is_read_and_checked(tmp_path):
    (tmp_path / "synthesis-grunge.toml").write_text(
        '[providers.kiconnect]\ntype = "openai_compatible"\nbase_url = "https://x.org/v1"\nmax_concurrent = 2\n',
        encoding="utf-8")
    cfg = load_config(cwd=tmp_path, env={}, dotenv=False)
    assert cfg.provider("kiconnect").max_concurrent == 2
    (tmp_path / "synthesis-grunge.toml").write_text(
        '[providers.kiconnect]\ntype = "openai_compatible"\nmax_concurrent = 0\n', encoding="utf-8")
    with pytest.raises(ConfigError, match="max_concurrent"):
        load_config(cwd=tmp_path, env={}, dotenv=False)


def test_empty_answer_names_the_reason_and_json_error_shows_the_answer(monkeypatch):
    import httpx
    from synthesis_grunge.llm import LLMError, OpenAICompatibleLLM, complete_json

    class R:
        status_code = 200
        text = ""

        def __init__(self, payload):
            self._p = payload

        def json(self):
            return self._p

    answers = [{"choices": [{"finish_reason": "length", "message": {"content": "", "reasoning_content": "x" * 50}}]}]
    monkeypatch.setattr(httpx, "post", lambda url, headers, json, timeout: R(answers[0]))
    llm = OpenAICompatibleLLM("ide3", "GLM", "k", "https://x.org/v1", retries=0)
    with pytest.raises(LLMError, match="empty answer \\(finish_reason='length', 50 characters of reasoning"):
        llm.complete("s", "u")
    answers[0] = {"choices": [{"finish_reason": "stop", "message": {"content": "Sorry, I cannot do that."}}]}
    with pytest.raises(LLMError, match="the answer began with: 'Sorry, I cannot do that.'"):
        complete_json(llm, "s", "u")


def test_model_extra_body_switches_thinking_off_for_one_model(tmp_path):
    from synthesis_grunge.config import LLMOptions
    from synthesis_grunge.llm import build_llm, parse_json
    (tmp_path / "synthesis-grunge.toml").write_text('''
[providers.ide3]
type = "openai_compatible"
base_url = "https://x.org/api"
extra_body = { chat_template_kwargs = { enable_thinking = false } }

[providers.ide3.model_extra_body."zai-org/GLM-5.3"]
thinking = { type = "disabled" }
''', encoding="utf-8")
    cfg = load_config(cwd=tmp_path, env={}, dotenv=False)
    glm = build_llm(cfg.provider("ide3"), "zai-org/GLM-5.3", LLMOptions())
    qwen = build_llm(cfg.provider("ide3"), "Qwen/Qwen3.8-27B", LLMOptions())
    assert glm.extra_body == {"chat_template_kwargs": {"enable_thinking": False}, "thinking": {"type": "disabled"}}
    assert qwen.extra_body == {"chat_template_kwargs": {"enable_thinking": False}}
    assert parse_json('<think>maybe {"a": 2}</think>\n{"a": 1}') == {"a": 1}


def test_prompt_suffix_is_sent_but_not_part_of_the_cache_key(tmp_path, monkeypatch):
    from synthesis_grunge import llm as llm_mod

    (tmp_path / "synthesis-grunge.toml").write_text(
        '[models]\ndefault = "ide3:zai-org/GLM-5.3"\n'
        '[providers.ide3]\ntype = "openai_compatible"\nbase_url = "https://x.example/v1"\n'
        'model_prompt_suffix = { "zai-org/GLM-5.3" = " /nothink" }\n', encoding="utf-8")
    cfg = load_config(cwd=tmp_path, env={}, dotenv=False)
    sent = []

    def fake_post(url, headers, body, timeout, retries):
        sent.append(body["messages"][1]["content"])
        return {"choices": [{"message": {"content": "ok"}, "finish_reason": "stop"}]}

    monkeypatch.setattr(llm_mod, "_post_with_retry", fake_post)
    spec, model = cfg.resolve("cells")
    client = llm_mod.CachedLLM(llm_mod.build_llm(spec, model, cfg.llm), tmp_path / "cache")
    assert client.complete("s", "Hello") == "ok"
    assert sent == ["Hello /nothink"]
    assert client.complete("s", "Hello") == "ok" and len(sent) == 1  # cached under the prompt without suffix


def test_screening_fallback_never_answers_with_another_raters_model():
    from synthesis_grunge.llm import FallbackLLM, LLMError
    from synthesis_grunge.screening import _rating

    class Broken:
        name = "p:glm"

        def complete(self, system, user):
            raise LLMError("empty answer")

    class Qwen:
        name = "p:qwen"

        def complete(self, system, user):
            return '{"decision": "include"}'

    llm = FallbackLLM(Broken(), Qwen())
    _, rating = _rating(1, llm, "x", {"E0"}, frozenset({"p:qwen", "p:gpt"}))
    assert rating["decision"] == "error" and "another rater" in rating["reason"]
    _, rating = _rating(1, llm, "x", {"E0"}, frozenset({"p:gpt"}))
    assert rating["decision"] == "include" and rating["model"] == "p:qwen"


def test_timeouts_are_retried_once_only(monkeypatch):
    import httpx
    from synthesis_grunge import llm as llm_mod

    calls = []

    def slow(*a, **k):
        calls.append(1)
        raise httpx.ReadTimeout("slow")

    monkeypatch.setattr(llm_mod.httpx, "post", slow)
    monkeypatch.setattr(llm_mod.time, "sleep", lambda s: None)
    import pytest

    with pytest.raises(llm_mod.LLMError, match="no answer after"):
        llm_mod._post_with_retry("https://x", {}, {"model": "m"}, 1, retries=5)
    assert len(calls) == 2


def test_themes_with_descriptions(tmp_path):
    (tmp_path / "synthesis-grunge.toml").write_text(
        '[synthesis]\nthemes = ["Plain", { label = "Mobility", description = "Leaving the classroom." }]\n',
        encoding="utf-8")
    cfg = load_config(cwd=tmp_path, env={}, dotenv=False)
    assert cfg.synthesis.themes == ["Plain", "Mobility"]
    assert cfg.theme_descriptions == {"Mobility": "Leaving the classroom."}
    (tmp_path / "synthesis-grunge.toml").write_text('[synthesis]\nthemes = [{ name = "x" }]\n', encoding="utf-8")
    import pytest

    with pytest.raises(ConfigError):
        load_config(cwd=tmp_path, env={}, dotenv=False)
