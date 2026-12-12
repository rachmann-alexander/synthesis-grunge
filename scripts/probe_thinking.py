"""Which switch turns off the thinking of a model behind an OpenAI-compatible server?

Sends the same screening question to one model with different "thinking off" parameters, in parallel, and
reports time, finish_reason, length of answer and of reasoning, and whether the answer is valid JSON.
Also prints what the server says about the model (/models): an Open WebUI workspace model such as
ultrabrain shows its base model and its preset parameters there.

    uv run python scripts/probe_thinking.py mobile-learning-spaces
    uv run python scripts/probe_thinking.py mobile-learning-spaces ide3:zai-org/GLM-5.3 ide3:ultrabrain

Reads the API key from .env like sgr does. Writes .cache/probe_thinking.json in the project folder.
"""
from __future__ import annotations

import json
import sys
import time
from concurrent.futures import ThreadPoolExecutor
from pathlib import Path

import httpx

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "src"))
from synthesis_grunge import prompts  # noqa: E402
from synthesis_grunge.config import load_config  # noqa: E402
from synthesis_grunge.llm import parse_json  # noqa: E402

TIMEOUT = 240  # seconds per request
MAX_TOKENS = 6000

ABSTRACT = (
    "Title: Lernen am anderen Ort. Exkursionen als Lehrformat im Studium der Sozialen Arbeit\n"
    "Abstract: Der Beitrag beschreibt ein Seminar, in dem Studierende in Kleingruppen Einrichtungen im "
    "Stadtteil besuchen, Interviews mit Fachkräften führen und ihre Beobachtungen in einem Lerntagebuch "
    "reflektieren. Die Exkursionen finden zu Fuß und mit öffentlichen Verkehrsmitteln statt. Wir berichten "
    "über die Gestaltung, die Lernziele und die Erfahrungen aus drei Semestern."
)

VARIANTS = {
    "plain": {},
    "chat_template_kwargs enable_thinking=false": {"chat_template_kwargs": {"enable_thinking": False}},
    "thinking type=disabled": {"thinking": {"type": "disabled"}},
    "chat_template_kwargs thinking=false (DeepSeek)": {"chat_template_kwargs": {"thinking": False}},
    "reasoning_effort=none": {"reasoning_effort": "none"},
    "reasoning_effort=low": {"reasoning_effort": "low"},
    "think=false (Ollama)": {"think": False},
    "/nothink at the end of the prompt": {"_suffix": " /nothink"},
    "/no_think at the end of the prompt": {"_suffix": " /no_think"},
}


def question(project: Path) -> tuple[str, str]:
    cfg = load_config(project=project)
    sc = cfg.screening
    themes = [f"{t} ({cfg.theme_descriptions[t]})" if cfg.theme_descriptions.get(t) else t
              for t in cfg.synthesis.themes]
    crit = [{"id": "E0", "text": "Not related to the research question or to any of the themes"}]
    crit += [{"id": f"E{i}", "text": t} for i, t in enumerate(sc.exclusion_criteria, start=1)]
    user = prompts.screening("S999", "probe.pdf", cfg.synthesis.research_question, themes,
                             list(sc.inclusion_criteria), crit, cfg.synthesis.language, ABSTRACT)
    return prompts.system(), user


def ask(url: str, headers: dict, model: str, system: str, user: str, extra: dict) -> dict:
    extra = dict(extra)
    suffix = extra.pop("_suffix", "")
    body = {"model": model, "max_tokens": MAX_TOKENS, "temperature": 0,
            "messages": [{"role": "system", "content": system}, {"role": "user", "content": user + suffix}]}
    body.update(extra)
    start = time.time()
    try:
        r = httpx.post(url, headers=headers, json=body, timeout=TIMEOUT)
    except httpx.TimeoutException:
        return {"seconds": round(time.time() - start), "error": f"no answer within {TIMEOUT} s"}
    except httpx.HTTPError as e:
        return {"seconds": round(time.time() - start), "error": f"{type(e).__name__}: {e}"}
    seconds = round(time.time() - start, 1)
    if r.status_code >= 400:
        return {"seconds": seconds, "error": f"HTTP {r.status_code}: {r.text[:200]}"}
    data = r.json()
    choice = (data.get("choices") or [{}])[0]
    msg = choice.get("message") or {}
    content = msg.get("content") or ""
    reasoning = msg.get("reasoning_content") or msg.get("reasoning") or ""
    try:
        parse_json(content)
        valid = True
    except Exception:
        valid = False
    usage = data.get("usage") or {}
    return {"seconds": seconds, "finish_reason": choice.get("finish_reason"), "answer_chars": len(content),
            "reasoning_chars": len(reasoning), "think_tag_in_answer": "<think>" in content, "valid_json": valid,
            "completion_tokens": usage.get("completion_tokens"), "answer_start": content[:120]}


def main() -> int:
    if len(sys.argv) < 2:
        print(__doc__)
        return 2
    project = Path("projects") / sys.argv[1]
    refs = sys.argv[2:] or ["ide3:zai-org/GLM-5.3", "ide3:ultrabrain"]
    cfg = load_config(project=project)  # also loads .env
    system, user = question(project)
    report = {}
    for ref in refs:
        provider, model = ref.split(":", 1)
        spec = cfg.provider(provider)
        import os

        key = os.environ.get(spec.api_key_env or "", "")
        headers = {"content-type": "application/json", **({"authorization": f"Bearer {key}"} if key else {})}
        base = spec.base_url.rstrip("/")
        print(f"\n=== {ref}  ({base})")
        try:
            models = httpx.get(f"{base}/models", headers=headers, timeout=30).json()
            entry = next((m for m in models.get("data", []) if m.get("id") == model), None)
            if entry:
                info = entry.get("info") or {}
                print("server says:", json.dumps({"owned_by": entry.get("owned_by"),
                                                  "base_model_id": info.get("base_model_id"),
                                                  "params": info.get("params"),
                                                  "connection_type": entry.get("connection_type")},
                                                 ensure_ascii=False)[:600])
        except Exception as e:  # informative only
            print("models list not readable:", e)
        url = f"{base}/chat/completions"
        with ThreadPoolExecutor(max_workers=len(VARIANTS)) as pool:
            futures = {name: pool.submit(ask, url, headers, model, system, user, extra)
                       for name, extra in VARIANTS.items()}
            results = {name: f.result() for name, f in futures.items()}
        report[ref] = results
        for name, res in results.items():
            if "error" in res:
                print(f"  {name:<42} {res['seconds']:>6} s  ERROR {res['error'][:110]}")
            else:
                print(f"  {name:<42} {res['seconds']:>6} s  finish={res['finish_reason']!s:<7} "
                      f"answer={res['answer_chars']:>5}  reasoning={res['reasoning_chars']:>6}  "
                      f"json={'yes' if res['valid_json'] else 'NO '}  tokens={res['completion_tokens']}")
    out = project / ".cache" / "probe_thinking.json"
    out.parent.mkdir(exist_ok=True)
    out.write_text(json.dumps(report, ensure_ascii=False, indent=1), encoding="utf-8")
    print(f"\nDetails: {out}")
    print("Good: short time, finish=stop, json=yes, reasoning=0. Send me the output.")
    return 0


if __name__ == "__main__":
    sys.exit(main())
