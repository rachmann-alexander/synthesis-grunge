"""LLM clients: Anthropic natively; OpenAI, xAI, Gemini, Ollama and own servers via the OpenAI-compatible API."""

from __future__ import annotations

import hashlib
import json
import contextlib
import logging
import re
import threading
import time
from dataclasses import dataclass
from pathlib import Path
from typing import TYPE_CHECKING, Protocol

import httpx

if TYPE_CHECKING:
    from .config import Config, LLMOptions, ProviderSpec

log = logging.getLogger(__name__)


class LLM(Protocol):
    name: str

    def complete(self, system: str, user: str) -> str: ...


RETRY_STATUS = {408, 409, 429, 500, 502, 503, 504, 529}


class LLMError(RuntimeError):
    pass


_SLOTS: dict[str, threading.Semaphore] = {}
_SLOTS_LOCK = threading.Lock()


@contextlib.contextmanager
def _slot(provider: str, limit: int | None):
    """At most `limit` requests to one provider at the same time (max_concurrent in [providers.x])."""
    if not limit:
        yield
        return
    with _SLOTS_LOCK:
        sem = _SLOTS.setdefault(provider, threading.BoundedSemaphore(limit))
    with sem:
        yield


TIMEOUT_RETRIES = 1  # a model that thinks too long for the timeout will do so again: retry once only


def _post_with_retry(url: str, headers: dict, body: dict, timeout: float, retries: int = 5) -> dict:
    delay = 2.0
    model = body.get("model", "?")
    timeouts = 0
    for attempt in range(retries + 1):
        try:
            r = httpx.post(url, headers=headers, json=body, timeout=timeout)
        except httpx.TimeoutException as e:
            timeouts += 1
            problem = f"no answer after {timeout:.0f} s ({type(e).__name__})"
            if attempt == retries or timeouts > TIMEOUT_RETRIES:
                raise LLMError(f"{model} @ {url}: {problem}") from e
        except httpx.TransportError as e:
            problem = f"network error: {e}"
            if attempt == retries:
                raise LLMError(f"{model} @ {url}: {problem}") from e
        else:
            if r.status_code == 200:
                try:
                    return r.json()
                except ValueError as e:
                    raise LLMError(f"{model} @ {url}: response is not JSON: {r.text[:300]}") from e
            problem = f"HTTP {r.status_code}: {r.text[:500]}"
            if r.status_code not in RETRY_STATUS or attempt == retries:
                raise LLMError(f"{model} @ {url}: {problem}")
        log.warning("%s: %s; attempt %d/%d in %.0f s", model, problem, attempt + 2, retries + 1, delay)
        time.sleep(delay)
        delay = min(delay * 2, 60)
    raise LLMError("unreachable")


@dataclass
class AnthropicLLM:
    model: str
    api_key: str
    base_url: str = "https://api.anthropic.com/v1"
    max_tokens: int = 8000
    temperature: float = 0.0
    timeout: float = 300.0
    extra_body: dict | None = None
    retries: int = 5

    @property
    def name(self) -> str:
        return f"anthropic:{self.model}"

    def complete(self, system: str, user: str) -> str:
        data = _post_with_retry(
            f"{self.base_url}/messages",
            {"x-api-key": self.api_key, "anthropic-version": "2023-06-01", "content-type": "application/json"},
            {
                "model": self.model,
                "max_tokens": self.max_tokens,
                "temperature": self.temperature,
                "system": system,
                "messages": [{"role": "user", "content": user}],
                **(self.extra_body or {}),
            },
            self.timeout,
            self.retries,
        )
        return "".join(b.get("text", "") for b in data.get("content", []) if b.get("type") == "text")


@dataclass
class OpenAICompatibleLLM:
    provider: str
    model: str
    api_key: str
    base_url: str
    max_tokens: int = 8000
    temperature: float = 0.0
    timeout: float = 300.0
    extra_body: dict | None = None
    retries: int = 5
    token_param: str = "max_tokens"  # becomes max_completion_tokens if the model asks for it
    send_temperature: bool = True
    max_concurrent: int | None = None
    prompt_suffix: str = ""  # appended to the user prompt below the cache, e.g. " /nothink"

    @property
    def name(self) -> str:
        return f"{self.provider}:{self.model}"

    def complete(self, system: str, user: str) -> str:
        user = user + self.prompt_suffix
        headers = {"content-type": "application/json"}
        if self.api_key:
            headers["authorization"] = f"Bearer {self.api_key}"
        url = f"{self.base_url.rstrip('/')}/chat/completions"
        for _ in range(3):  # at most two adaptations to what the model accepts
            token_param, send_temperature = self.token_param, self.send_temperature
            body = {"model": self.model, token_param: self.max_tokens,
                    "messages": [{"role": "system", "content": system}, {"role": "user", "content": user}]}
            if send_temperature:
                body["temperature"] = self.temperature
            body.update(self.extra_body or {})
            try:
                with _slot(self.provider, self.max_concurrent):
                    data = _post_with_retry(url, headers, body, self.timeout, self.retries)
                break
            except LLMError as e:
                if not self._adapt(str(e), token_param, send_temperature):
                    raise
        try:
            choice = data["choices"][0]
            message = choice["message"]
        except (KeyError, IndexError, TypeError) as e:
            raise LLMError(f"Unexpected response: {str(data)[:500]}") from e
        content = message.get("content") or ""
        if not content.strip():
            reasoning = message.get("reasoning_content") or message.get("reasoning") or ""
            raise LLMError(f"{self.name}: empty answer (finish_reason={choice.get('finish_reason')!r}"
                           + (f", {len(reasoning)} characters of reasoning instead of an answer" if reasoning else "")
                           + ")")
        return content

    def _adapt(self, error: str, sent_param: str, sent_temperature: bool) -> bool:
        """Newer OpenAI models (reasoning models) reject max_tokens and a temperature other than the
        default. Recognise the error, change the request and say so in the log. Decides by what this
        request sent: parallel requests may have failed before another one adapted the client."""
        if "HTTP 400" not in error:
            return False
        if "max_completion_tokens" in error and sent_param != "max_completion_tokens":
            if self.token_param != "max_completion_tokens":
                self.token_param = "max_completion_tokens"
                log.info("%s: uses max_completion_tokens instead of max_tokens", self.name)
            return True
        if "temperature" in error and sent_temperature:
            if self.send_temperature:
                self.send_temperature = False
                log.info("%s: does not accept temperature %s; sent without", self.name, self.temperature)
            return True
        return False

        try:
            return data["choices"][0]["message"]["content"] or ""
        except (KeyError, IndexError) as e:
            raise LLMError(f"Unexpected response: {str(data)[:500]}") from e


def build_llm(spec: "ProviderSpec", model: str, opts: "LLMOptions") -> LLM:
    """Builds the client for a provider from the configuration."""
    if not spec.has_credentials():
        raise LLMError(f"API key missing for provider '{spec.name}': set {spec.api_key_env} in .env.")
    key = spec.api_key or ""
    if spec.type == "anthropic":
        return AnthropicLLM(model=model, api_key=key, base_url=spec.url, temperature=opts.temperature,
                            max_tokens=opts.max_tokens, timeout=opts.timeout, extra_body=spec.extra_body_for(model))
    return OpenAICompatibleLLM(provider=spec.name, model=model, api_key=key, base_url=spec.url,
                               temperature=opts.temperature, max_tokens=opts.max_tokens, timeout=opts.timeout,
                               extra_body=spec.extra_body_for(model), max_concurrent=spec.max_concurrent,
                               prompt_suffix=(spec.model_prompt_suffix or {}).get(model, ""))


def cache_dir(cfg: "Config") -> Path:
    """Every project has its own cache; without a project a shared folder is used."""
    from .project import CACHE_DIR

    return (cfg.project_dir / CACHE_DIR) if cfg.project_dir else Path(".synthesis_cache")


def build_models(cfg: "Config") -> dict[str, LLM]:
    """One client per role; equal model references share a client (and the cache).
    If [models] fallback is set, the fallback model steps in when a model fails."""
    from .config import STEP_ROLES, parse_ref

    clients: dict[str, LLM] = {}

    def client_for(ref: str) -> LLM:
        if ref not in clients:
            provider, model = parse_ref(ref)
            client = build_llm(cfg.provider(provider), model, cfg.llm)
            if cfg.run.cache:
                client = CachedLLM(client, cache_dir(cfg))
            clients[ref] = client
        return clients[ref]

    fallback_ref = cfg.model_ref("fallback")
    fallback = client_for(fallback_ref) if fallback_ref else None
    wrapped: dict[str, LLM] = {}
    out: dict[str, LLM] = {}
    for role in STEP_ROLES:
        ref = cfg.model_ref(role)
        if fallback is None or ref == fallback_ref:
            out[role] = client_for(ref)
        else:
            if ref not in wrapped:
                wrapped[ref] = FallbackLLM(client_for(ref), fallback)
            out[role] = wrapped[ref]
    return out


class FallbackLLM:
    """Primary model with a fallback. If the primary model fails for good, the fallback answers."""

    def __init__(self, primary: LLM, fallback: LLM):
        self.primary = primary
        self.fallback = fallback
        self.used = 0
        self._lock = threading.Lock()

    @property
    def name(self) -> str:
        return f"{self.primary.name} (fallback: {self.fallback.name})"

    def note_fallback(self, err: Exception) -> None:
        with self._lock:
            self.used += 1
        log.warning("%s failed (%s); fallback model %s steps in", self.primary.name,
                    str(err)[:320], self.fallback.name)

    def complete(self, system: str, user: str) -> str:
        try:
            return self.primary.complete(system, user)
        except LLMError as e:
            self.note_fallback(e)
            return self.fallback.complete(system, user)


class CachedLLM:
    """Stores answers per (model, prompt) on disk; repeated runs cost nothing."""

    def __init__(self, inner: LLM, cache_dir: Path):
        self.inner = inner
        self.cache_dir = cache_dir
        self.cache_dir.mkdir(parents=True, exist_ok=True)

    @property
    def name(self) -> str:
        return self.inner.name

    def complete(self, system: str, user: str) -> str:
        key = hashlib.sha256(f"{self.inner.name}\x00{system}\x00{user}".encode()).hexdigest()
        path = self.cache_dir / f"{key}.txt"
        if path.exists():
            return path.read_text(encoding="utf-8")
        out = self.inner.complete(system, user)
        path.write_text(out, encoding="utf-8")
        return out

    def forget(self, system: str, user: str) -> None:
        key = hashlib.sha256(f"{self.inner.name}\x00{system}\x00{user}".encode()).hexdigest()
        (self.cache_dir / f"{key}.txt").unlink(missing_ok=True)


def parse_json(text: str) -> dict:
    """Extracts the first JSON object from an LLM answer (also inside Markdown fences).
    Thinking that a model writes into its answer (<think>...</think>) is removed first."""
    text = re.sub(r"(?s)<think>.*?</think>", "", text)
    if "<think>" in text:  # thinking without end: the answer was cut off inside it
        text = text.split("<think>", 1)[0]
    m = re.search(r"```(?:json)?\s*(.*?)```", text, re.S)
    if m:
        text = m.group(1)
    start = text.find("{")
    end = text.rfind("}")
    if start == -1 or end <= start:
        raise ValueError("No JSON object in the answer")
    return json.loads(text[start : end + 1])


def complete_json(llm: LLM, system: str, user: str, retries: int = 2) -> dict:
    if isinstance(llm, FallbackLLM):
        try:
            return complete_json(llm.primary, system, user, retries)
        except LLMError as e:
            llm.note_fallback(e)
            return complete_json(llm.fallback, system, user, retries)
    prompt = user
    last_err: Exception | None = None
    raw = ""
    for _ in range(retries + 1):
        raw = llm.complete(system, prompt)
        try:
            return parse_json(raw)
        except (ValueError, json.JSONDecodeError) as e:
            last_err = e
            if isinstance(llm, CachedLLM):
                llm.forget(system, prompt)
            prompt = (
                f"{user}\n\nYour previous answer was not valid JSON ({e}). "
                "Answer again with exactly one valid JSON object and nothing else."
            )
    start = " ".join(raw.split())[:160]
    raise LLMError(f"No valid JSON answer: {last_err}; the answer began with: {start!r}")
