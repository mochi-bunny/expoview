"""LLM client interface: Anthropic SDK direct calls with prompt caching + offline fake."""

from __future__ import annotations

import json
import os
import re
import shutil
import subprocess
import tempfile
import time
from collections.abc import Callable
from dataclasses import dataclass, field
from typing import Any, Protocol

from revsurf.config import (
    GEMINI_MODELS,
    GEMINI_PRICING_PER_MTOK,
    MODEL_PRICING_PER_MTOK,
    SARVAM_LONG_PROMPT_CHARS,
    SARVAM_MODELS,
    SARVAM_PRICING_PER_MTOK,
)
from revsurf.hashing import canonical_json, sha256_prefixed


@dataclass(frozen=True)
class CacheBlock:
    text: str
    cache_ttl: str | None = None  # "1h", "5m", or None (uncached)

    def to_anthropic_block(self) -> dict[str, object]:
        block: dict[str, object] = {"type": "text", "text": self.text}
        if self.cache_ttl:
            cc: dict[str, str] = {"type": "ephemeral"}
            if self.cache_ttl == "1h":
                cc["ttl"] = "1h"
            block["cache_control"] = cc
        return block


@dataclass(frozen=True)
class BuiltPrompt:
    role: str
    model: str
    system_blocks: tuple[CacheBlock, ...]
    task_text: str
    tools: tuple[str, ...] = ()

    @property
    def prefix_hash(self) -> str:
        """Deterministic hash of the cached prefix (tools + system blocks)."""
        payload = {
            "model": self.model,
            "role": self.role,
            "system": [
                {"cache_ttl": b.cache_ttl, "text": b.text} for b in self.system_blocks
            ],
            "tools": sorted(self.tools),
        }
        return sha256_prefixed(canonical_json(payload))


@dataclass(frozen=True)
class LLMResponse:
    text: str
    model: str
    prefix_hash: str
    input_tokens: int
    cache_creation_tokens: int
    cache_read_tokens: int
    cost: float


class LLMError(RuntimeError):
    """A model provider is unavailable, misconfigured, or returned an error."""


class LLMClient(Protocol):
    def model_label(self, model: str) -> str:
        """Provenance label stored with every output, e.g. 'offline-fake:<model>'."""
        ...

    def complete(self, prompt: BuiltPrompt, max_tokens: int = 512) -> LLMResponse:
        ...

    def warm(self, prompt: BuiltPrompt) -> LLMResponse:
        ...


def estimate_cost(
    model: str,
    input_tokens: int,
    cache_read_tokens: int,
    cache_creation_tokens: int,
) -> float:
    inp_rate, read_rate, write_rate = MODEL_PRICING_PER_MTOK.get(model, (3.0, 0.3, 3.75))
    cost = (
        input_tokens * inp_rate
        + cache_read_tokens * read_rate
        + cache_creation_tokens * write_rate
    ) / 1_000_000.0
    return round(cost, 6)


class AnthropicLLMClient:
    """Direct Anthropic Messages API client with explicit per-role cache breakpoints."""

    # Thinking counts towards max_tokens, so answers need room beyond their own length.
    THINKING_HEADROOM = 8000

    def __init__(self, api_key: str | None = None) -> None:
        self._api_key = api_key or os.environ.get("ANTHROPIC_API_KEY", "")
        if not self._api_key:
            raise LLMError(
                "ANTHROPIC_API_KEY is not set. Use --provider claude-code to use your local "
                "Claude Code login, --provider gemini or sarvam with that key, or --offline "
                "for fake responses."
            )
        try:
            import anthropic  # type: ignore[import-untyped]
        except ImportError as exc:
            raise LLMError(
                "The anthropic package is not installed. Install the engine with its AI extras: "
                "pip install 'revsurf[ai]' or pip install -r requirements.txt, use --provider "
                "claude-code, or use --offline for fake responses."
            ) from exc

        self._client = anthropic.Anthropic(api_key=self._api_key)

    # The agent backend seam reads this; the mapping lives in backends.py, because llm must
    # not import the runners (see the import-linter blinding contract).
    agent_kind = "claude"
    uses_local_login = False

    def model_label(self, model: str) -> str:
        return model

    def _create(self, prompt: BuiltPrompt, max_tokens: int) -> Any:
        import anthropic

        try:
            return self._client.messages.create(
                model=prompt.model,
                max_tokens=max_tokens,
                system=[b.to_anthropic_block() for b in prompt.system_blocks],
                messages=[{"role": "user", "content": prompt.task_text}],
            )
        except anthropic.APIStatusError as exc:
            body = exc.body if isinstance(exc.body, dict) else {}
            detail = (body.get("error") or {}).get("message") or exc.message
            raise LLMError(f"Anthropic API error {exc.status_code}: {detail}") from exc
        except anthropic.APIError as exc:
            raise LLMError(f"Could not reach the Anthropic API: {exc.message}") from exc

    def complete(self, prompt: BuiltPrompt, max_tokens: int = 512) -> LLMResponse:
        resp = self._create(prompt, max_tokens + self.THINKING_HEADROOM)
        if resp.stop_reason != "end_turn":
            raise LLMError(f"{prompt.model} did not finish its answer ({resp.stop_reason}).")
        return self._response(prompt, resp)

    def _response(self, prompt: BuiltPrompt, resp: Any) -> LLMResponse:
        usage = resp.usage
        in_tok = int(getattr(usage, "input_tokens", 0) or 0)
        cc_tok = int(getattr(usage, "cache_creation_input_tokens", 0) or 0)
        cr_tok = int(getattr(usage, "cache_read_input_tokens", 0) or 0)
        text = "".join(
            getattr(block, "text", "")
            for block in resp.content
            if getattr(block, "type", "") == "text"
        )
        return LLMResponse(
            text=text.strip(),
            model=prompt.model,
            prefix_hash=prompt.prefix_hash,
            input_tokens=in_tok,
            cache_creation_tokens=cc_tok,
            cache_read_tokens=cr_tok,
            cost=estimate_cost(prompt.model, in_tok, cr_tok, cc_tok),
        )

    def warm(self, prompt: BuiltPrompt) -> LLMResponse:
        return self._response(prompt, self._create(prompt, 1))


class ClaudeCodeLLMClient:
    """Runs each prompt as a separate, isolated `claude -p` process (local testing only).

    Uses the developer's own Claude Code login instead of an API key. Blinding holds because
    every call is a new process with no tools, MCP servers, settings, CLAUDE.md or memory,
    started in an empty temporary directory. The model sees only the BuiltPrompt, plus the
    generic environment and account details Claude Code adds itself.

    `max_tokens` is not enforced, and token counts include Claude Code's own overhead, so they
    are not comparable with direct API calls.
    """

    ISOLATION_FLAGS: tuple[str, ...] = (
        "--tools", "",
        "--safe-mode",
        "--restricted",
        "--strict-mcp-config",
        "--disable-slash-commands",
        "--no-session-persistence",
    )

    def __init__(self, executable: str | None = None, timeout_s: float = 180.0) -> None:
        found = executable or shutil.which("claude")
        if not found:
            raise LLMError("The `claude` command was not found. Install Claude Code and log in.")
        self._executable = found
        self._timeout_s = timeout_s

    agent_kind = "claude"
    uses_local_login = True

    def model_label(self, model: str) -> str:
        return f"claude-code:{model}"

    def build_command(self, prompt: BuiltPrompt) -> list[str]:
        return [
            self._executable,
            "-p",
            "--model", prompt.model,
            "--system-prompt", "\n\n".join(b.text for b in prompt.system_blocks),
            "--output-format", "json",
            *self.ISOLATION_FLAGS,
        ]

    def complete(self, prompt: BuiltPrompt, max_tokens: int = 512) -> LLMResponse:
        # Drop API credentials so calls use the Claude Code login the user asked for.
        env = {
            k: v
            for k, v in os.environ.items()
            if k not in ("ANTHROPIC_API_KEY", "ANTHROPIC_AUTH_TOKEN")
        }
        with tempfile.TemporaryDirectory(prefix="isolated-") as empty_dir:
            try:
                proc = subprocess.run(
                    self.build_command(prompt),
                    input=prompt.task_text,
                    cwd=empty_dir,
                    env=env,
                    capture_output=True,
                    text=True,
                    check=False,
                    timeout=self._timeout_s,
                )
            except subprocess.TimeoutExpired as exc:
                raise LLMError(f"Claude Code timed out after {self._timeout_s:.0f}s") from exc
        try:
            payload = json.loads(proc.stdout)
        except json.JSONDecodeError as exc:
            detail = (proc.stderr or proc.stdout).strip()[:500]
            raise LLMError(f"Claude Code failed (exit {proc.returncode}): {detail}") from exc
        text = str(payload.get("result") or "").strip()
        if proc.returncode != 0 or payload.get("is_error") or not text:
            raise LLMError(f"Claude Code failed (exit {proc.returncode}): {text[:500]}")
        usage = payload.get("usage") or {}
        return LLMResponse(
            text=text,
            model=self.model_label(prompt.model),
            prefix_hash=prompt.prefix_hash,
            input_tokens=int(usage.get("input_tokens") or 0),
            cache_creation_tokens=int(usage.get("cache_creation_input_tokens") or 0),
            cache_read_tokens=int(usage.get("cache_read_input_tokens") or 0),
            cost=round(float(payload.get("total_cost_usd") or 0.0), 6),
        )

    def warm(self, prompt: BuiltPrompt) -> LLMResponse:
        return self.complete(prompt, max_tokens=1)


class OpenCodeLLMClient:
    """Runs each prompt as a separate `opencode run` process with no tools.

    The model and provider come from the user's own opencode configuration, so any API
    OpenCode supports works. Isolation mirrors ClaudeCodeLLMClient: a fresh process in an
    empty temporary directory, standalone and archived, so nothing of the user's setup is
    touched and no session persists. The CLI takes no system prompt, so the role's
    instructions lead the message. Token counts are the CLI's, and not comparable with
    direct API calls; opencode does not report them, so they are zeros.
    """

    agent_kind = "opencode"

    def __init__(self, executable: str | None = None, timeout_s: float = 180.0) -> None:
        found = executable or shutil.which("opencode")
        if not found:
            raise LLMError(
                "The `opencode` command was not found. Install OpenCode (https://opencode.ai) "
                "and log in to a provider with `opencode auth login`."
            )
        self._executable = found
        self._timeout_s = timeout_s

    def model_label(self, model: str) -> str:
        return f"opencode:{model}"

    def build_command(self, prompt: BuiltPrompt) -> list[str]:
        system = "\n\n".join(b.text for b in prompt.system_blocks)
        message = f"{system}\n\n{prompt.task_text}" if system else prompt.task_text
        return [self._executable, "run", "--format", "json", "--archived", message]

    def complete(self, prompt: BuiltPrompt, max_tokens: int = 512) -> LLMResponse:
        with tempfile.TemporaryDirectory(prefix="isolated-") as empty_dir:
            try:
                proc = subprocess.run(
                    self.build_command(prompt),
                    cwd=empty_dir,
                    env=os.environ.copy(),
                    capture_output=True,
                    text=True,
                    check=False,
                    timeout=self._timeout_s,
                )
            except subprocess.TimeoutExpired as exc:
                raise LLMError(f"OpenCode timed out after {self._timeout_s:.0f}s") from exc
        return LLMResponse(
            text=_reply_text(proc),
            model=self.model_label(prompt.model),
            prefix_hash=prompt.prefix_hash,
            input_tokens=0,
            cache_creation_tokens=0,
            cache_read_tokens=0,
            cost=0.0,
        )

    def warm(self, prompt: BuiltPrompt) -> LLMResponse:
        return self.complete(prompt, max_tokens=1)


def _reply_text(proc: subprocess.CompletedProcess[str]) -> str:
    """The final answer from an `opencode run --format json` process.

    The output is newline-delimited JSON with text parts throughout; the strings are joined
    in order. A plain-text answer from an older CLI is used as it is.
    """
    texts: list[str] = []
    for line in proc.stdout.splitlines():
        try:
            payload = json.loads(line)
        except json.JSONDecodeError:
            continue
        _collect_text(payload, texts)
    if texts:
        return "\n".join(texts).strip()
    if proc.returncode != 0:
        detail = (proc.stderr or proc.stdout).strip()[:500]
        raise LLMError(f"OpenCode failed (exit {proc.returncode}): {detail}")
    detail = proc.stdout.strip() or proc.stderr.strip()
    if not detail:
        raise LLMError("OpenCode returned no answer.")
    return detail


def _collect_text(payload: Any, out: list[str]) -> None:
    """Gather answer text from a JSON message, skipping metadata fields.

    Strings count when they are the whole message, sit under a `text` key (the content-part
    shape), or are nested in lists and objects. Fields such as `type` or `role` hold words
    like "text" themselves, so their values are not answers and are skipped.
    """
    if isinstance(payload, str):
        if payload.strip():
            out.append(payload)
    elif isinstance(payload, list):
        for item in payload:
            _collect_text(item, out)
    elif isinstance(payload, dict):
        for key, value in payload.items():
            if key == "text" and isinstance(value, str) or isinstance(value, (list, dict)):
                _collect_text(value, out)


_RETRY_STATUSES = (429, 500, 502, 503, 504)
_MAX_ATTEMPTS = 6

# Told when a call waits to try again, so a long wait is not mistaken for a hang.
_wait_reporter: Callable[[str], None] | None = None


def report_waits(reporter: Callable[[str], None] | None) -> None:
    """Report retries and their waits through `reporter`, or stop reporting with None."""
    global _wait_reporter
    _wait_reporter = reporter


def _post_with_retries(
    service: str, client: Any, url: str, headers: dict[str, str], body: dict[str, Any]
) -> dict[str, Any]:
    """POST and return the JSON reply, waiting out rate limits, overloads and lost connections."""
    import httpx

    failure = ""
    for attempt in range(1, _MAX_ATTEMPTS + 1):
        delay = min(2.0**attempt, 30.0)
        try:
            resp = client.post(url, headers=headers, json=body)
        except httpx.HTTPError as exc:
            failure = f"Could not reach the {service} API ({type(exc).__name__})"
        else:
            try:
                payload = resp.json()
            except ValueError:
                payload = {}
            if resp.status_code == 200 and payload:
                return dict(payload)
            error = payload.get("error") or {}
            failure = f"{service} API error {resp.status_code}: {error.get('message', '')[:500]}"
            if resp.status_code not in _RETRY_STATUSES:
                raise LLMError(failure)
            # Gemini's rate limits say how long to wait, e.g. {"retryDelay": "17s"}.
            for item in error.get("details") or []:
                match = re.fullmatch(r"([\d.]+)s", str(item.get("retryDelay", "")))
                if match:
                    delay = min(float(match.group(1)) + 1.0, 65.0)
        if attempt < _MAX_ATTEMPTS:
            if _wait_reporter is not None:
                reason = "rate limit" if " 429" in failure else failure.split(":")[0]
                _wait_reporter(
                    f"  waiting {delay:.0f}s for {service} ({reason}), "
                    f"try {attempt + 1} of {_MAX_ATTEMPTS}"
                )
            time.sleep(delay)
    raise LLMError(f"{failure} (gave up after {_MAX_ATTEMPTS} attempts)")


class GeminiLLMClient:
    """Direct Gemini API client.

    Blinding holds as with the Anthropic API: each call sends only the BuiltPrompt, with no tools
    and no history. The key travels in a header, never in the URL, so it cannot end up in logs.
    """

    BASE_URL = "https://generativelanguage.googleapis.com/v1beta/models"
    # Thinking counts toward the output limit, so it gets room on top of the answer.
    THINKING_HEADROOM = 4096

    def __init__(self, api_key: str | None = None, timeout_s: float = 120.0) -> None:
        self._api_key = (api_key or os.environ.get("GEMINI_API_KEY", "")).strip()
        if not self._api_key:
            raise LLMError(
                "GEMINI_API_KEY is not set. Create a key at https://aistudio.google.com/apikey "
                "and export it, or choose another --provider."
            )
        import httpx

        self._client = httpx.Client(timeout=timeout_s)

    def _model_for(self, model: str) -> tuple[str, str]:
        try:
            return GEMINI_MODELS[model]
        except KeyError:
            raise LLMError(f"No Gemini model is configured for {model}") from None

    def model_label(self, model: str) -> str:
        return self._model_for(model)[0]

    def build_body(self, prompt: BuiltPrompt, max_tokens: int) -> dict[str, Any]:
        _, thinking = self._model_for(prompt.model)
        return {
            "systemInstruction": {"parts": [{"text": b.text} for b in prompt.system_blocks]},
            "contents": [{"role": "user", "parts": [{"text": prompt.task_text}]}],
            "generationConfig": {
                "maxOutputTokens": max_tokens + self.THINKING_HEADROOM,
                "thinkingConfig": {"thinkingLevel": thinking},
            },
        }

    def _post(self, model: str, body: dict[str, Any]) -> dict[str, Any]:
        url = f"{self.BASE_URL}/{model}:generateContent"
        headers = {"x-goog-api-key": self._api_key}
        return _post_with_retries("Gemini", self._client, url, headers, body)

    def complete(self, prompt: BuiltPrompt, max_tokens: int = 512) -> LLMResponse:
        model = self.model_label(prompt.model)
        payload = self._post(model, self.build_body(prompt, max_tokens))
        blocked = (payload.get("promptFeedback") or {}).get("blockReason")
        candidate = (payload.get("candidates") or [{}])[0]
        parts = (candidate.get("content") or {}).get("parts") or []
        text = "".join(p.get("text", "") for p in parts if not p.get("thought")).strip()
        finish = candidate.get("finishReason", "")
        # A cut-off or filtered answer must not be stored as if it were complete.
        if blocked or finish != "STOP" or not text:
            reason = blocked or finish or "empty response"
            raise LLMError(f"Gemini ({model}) returned no complete answer: {reason}")
        usage = payload.get("usageMetadata") or {}
        cached = int(usage.get("cachedContentTokenCount") or 0)
        uncached = max(int(usage.get("promptTokenCount") or 0) - cached, 0)
        output = int(usage.get("candidatesTokenCount") or 0) + int(
            usage.get("thoughtsTokenCount") or 0
        )
        in_rate, cache_rate, out_rate = GEMINI_PRICING_PER_MTOK[model]
        cost = (uncached * in_rate + cached * cache_rate + output * out_rate) / 1_000_000.0
        return LLMResponse(
            text=text,
            model=model,
            prefix_hash=prompt.prefix_hash,
            input_tokens=uncached,
            cache_creation_tokens=0,  # Gemini caches implicitly and reports only reads
            cache_read_tokens=cached,
            cost=round(cost, 6),
        )

    def warm(self, prompt: BuiltPrompt) -> LLMResponse:
        return self.complete(prompt, max_tokens=1)


class SarvamLLMClient:
    """Direct Sarvam chat completions client. Sends only the BuiltPrompt: no tools, no history."""

    URL = "https://api.sarvam.ai/v2/chat/completions"
    # Summaries of large folders can run past the usual limit, so replies get some extra room.
    EXTRA_TOKENS = 1536
    MAX_CUT_OFF_REPLIES = 3

    # Replies normally take seconds, but some calls hang, so give up early and retry.
    def __init__(self, api_key: str | None = None, timeout_s: float = 45.0) -> None:
        self._api_key = (api_key or os.environ.get("SARVAM_API_KEY", "")).strip()
        if not self._api_key:
            raise LLMError(
                "SARVAM_API_KEY is not set. Create a key at https://dashboard.sarvam.ai "
                "and export it, or choose another --provider."
            )
        import httpx

        self._client = httpx.Client(timeout=timeout_s)

    def model_label(self, model: str) -> str:
        try:
            return SARVAM_MODELS[model]
        except KeyError:
            raise LLMError(f"No Sarvam model is configured for {model}") from None

    def complete(self, prompt: BuiltPrompt, max_tokens: int = 512) -> LLMResponse:
        model = self.model_label(prompt.model)
        system = "\n\n".join(b.text for b in prompt.system_blocks)
        too_long = len(system) + len(prompt.task_text) > SARVAM_LONG_PROMPT_CHARS
        body = {
            "model": "sarvam-105b" if too_long else model,
            "messages": [
                {"role": "system", "content": system},
                {"role": "user", "content": prompt.task_text},
            ],
            "max_tokens": max_tokens + self.EXTRA_TOKENS,
            "reasoning_effort": "none",
        }
        headers = {"api-subscription-key": self._api_key}
        # A reply sometimes repeats itself until it is cut off. Asking again usually fixes that.
        for _ in range(self.MAX_CUT_OFF_REPLIES):
            payload = _post_with_retries("Sarvam", self._client, self.URL, headers, body)
            choice = (payload.get("choices") or [{}])[0]
            if choice.get("finish_reason") != "length":
                break
        text = str((choice.get("message") or {}).get("content") or "").strip()
        finish = choice.get("finish_reason") or ""
        # A cut-off or filtered answer must not be stored as if it were complete.
        if finish != "stop" or not text:
            reason = finish if finish and finish != "stop" else "empty response"
            raise LLMError(f"Sarvam ({model}) returned no complete answer: {reason}")
        usage = payload.get("usage") or {}
        cached = int((usage.get("prompt_tokens_details") or {}).get("cached_tokens") or 0)
        uncached = max(int(usage.get("prompt_tokens") or 0) - cached, 0)
        output = int(usage.get("completion_tokens") or 0)  # includes reasoning
        in_rate, cache_rate, out_rate = SARVAM_PRICING_PER_MTOK[model]
        cost = (uncached * in_rate + cached * cache_rate + output * out_rate) / 1_000_000.0
        return LLMResponse(
            text=text,
            model=model,  # the configured model, so saved results stay valid for long prompts too
            prefix_hash=prompt.prefix_hash,
            input_tokens=uncached,
            cache_creation_tokens=0,
            cache_read_tokens=cached,
            cost=round(cost, 6),
        )

    def warm(self, prompt: BuiltPrompt) -> LLMResponse:
        return self.complete(prompt, max_tokens=1)


@dataclass
class FakeLLMClient:
    """Deterministic recorded-response fake with realistic prompt cache accounting."""

    responses: dict[str, str] = field(default_factory=dict)
    _seen_prefixes: set[str] = field(default_factory=set, repr=False)

    def model_label(self, model: str) -> str:
        return f"offline-fake:{model}"

    def complete(self, prompt: BuiltPrompt, max_tokens: int = 512) -> LLMResponse:
        prefix_hash = prompt.prefix_hash
        prefix_tokens = sum(max(len(b.text) // 4, 1) for b in prompt.system_blocks)
        task_tokens = max(len(prompt.task_text) // 4, 1)

        if prefix_hash in self._seen_prefixes:
            cache_read = prefix_tokens
            cache_create = 0
            uncached_in = task_tokens
        else:
            self._seen_prefixes.add(prefix_hash)
            cache_read = 0
            cache_create = prefix_tokens
            uncached_in = task_tokens

        text = self._synthesize(prompt)
        return LLMResponse(
            text=text,
            model=self.model_label(prompt.model),
            prefix_hash=prefix_hash,
            input_tokens=uncached_in,
            cache_creation_tokens=cache_create,
            cache_read_tokens=cache_read,
            cost=estimate_cost(prompt.model, uncached_in, cache_read, cache_create),
        )

    def warm(self, prompt: BuiltPrompt) -> LLMResponse:
        return self.complete(prompt, max_tokens=1)

    def _synthesize(self, prompt: BuiltPrompt) -> str:
        # Check exact overrides by key substring.
        for key, value in self.responses.items():
            if key in prompt.task_text:
                return value

        if prompt.role == "blind_summary":
            return _deterministic_blind_summary(prompt.task_text)
        if prompt.role == "drift_check":
            return _offline_drift_check(prompt.task_text)
        if prompt.role == "qa":
            return "# Offline placeholder: no tests were written."
        if prompt.role == "developer":
            return "Offline placeholder: no change was made."
        if prompt.role == "manager":
            return '{"verdict": "pass", "clause_id": "P-1", "reason": "verified against trace"}'
        return "OK"


def _offline_drift_check(task_text: str) -> str:
    """Offline stand-in that knows only the demo's retry bug. Real runs ask a model."""
    design, _, summary = task_text.lower().partition("<summary>")
    checks = []
    if "raise" in design and ("swallow" in summary or "returns none" in summary):
        checks.append(("re-raises the error", "swallows the error"))
    if "exponential" in design and "fixed" in summary:
        checks.append(("exponential backoff", "fixed delay"))
    if "retries 3" in design and "5 times" in summary:
        checks.append(("3 retries", "5 attempts"))
    found = [{"design": d, "code": c, "verdict": "differs"} for d, c in checks]
    return json.dumps(
        {"checks": found or [{"design": "offline", "code": "offline", "verdict": "match"}]}
    )


def _deterministic_blind_summary(task_text: str) -> str:
    """Offline blind summary synthesizer that reads ONLY the source snippet in task_text."""
    if task_text.startswith("Summarize the Python "):
        names = re.findall(r"^(?:async )?(?:def|class) (\w+)", task_text, flags=re.MULTILINE)
        blocks = "\n".join(f"DEFINE {name}" for name in names)
        return f"Offline placeholder: groups {len(names)} definitions.\n\n{blocks}".strip()
    low = task_text.lower()
    if "def with_backoff" in low:
        five = ("max_attempts: int=5", "max_attempts: int = 5", "max_attempts = 5", "range(5)")
        if any(text in low for text in five):
            return (
                "Retries up to 5 times with a fixed 2-second delay between attempts "
                "and swallows the final exception by returning None."
            )
        if "exponential" in low or "** attempt" in low:
            return "Retries up to 3 times with exponential backoff and re-raises on final failure."
    if "def compute_fee" in low:
        return (
            "Computes the transaction fee using Decimal arithmetic and rounds to "
            "2 decimal places with HALF_UP rounding."
        )
    if "def run_charge" in low:
        return (
            "Executes a billing charge through retry.with_backoff, computes the fee, "
            "and returns a charge receipt dictionary."
        )
    if "def post_entry" in low:
        return "Appends a balanced debit/credit ledger entry and checks the running total."
    if "def reconcile" in low:
        return (
            "Reconciles ledger entries against billing totals and flags any discrepancy "
            "above the tolerance threshold."
        )
    if "def round_currency" in low or "def round_money" in low:
        return "Rounds a Decimal monetary amount to two decimal places using ROUND_HALF_UP."
    return "Performs deterministic computation on its inputs with no external network calls."


def make_llm_client(provider: str = "anthropic", offline: bool = False) -> LLMClient:
    """Build the requested client. Never falls back to fake responses implicitly."""
    if offline:
        return FakeLLMClient()
    if provider == "claude-code":
        return ClaudeCodeLLMClient()
    if provider == "gemini":
        return GeminiLLMClient()
    if provider == "sarvam":
        return SarvamLLMClient()
    if provider == "anthropic":
        return AnthropicLLMClient()
    if provider == "opencode":
        return OpenCodeLLMClient()
    raise LLMError(f"Unknown provider: {provider}")
