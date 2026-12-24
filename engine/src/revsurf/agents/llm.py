"""LLM client interface: Anthropic SDK direct calls with prompt caching + offline fake."""

from __future__ import annotations

import os
from dataclasses import dataclass, field
from typing import Protocol

from revsurf.config import MODEL_PRICING_PER_MTOK
from revsurf.parse.hashing import canonical_json, sha256_prefixed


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


class LLMClient(Protocol):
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

    def __init__(self, api_key: str | None = None) -> None:
        self._api_key = api_key or os.environ.get("ANTHROPIC_API_KEY", "")
        if not self._api_key:
            raise RuntimeError("ANTHROPIC_API_KEY is not set. Use --offline for fake responses.")
        import anthropic  # type: ignore[import-untyped]

        self._client = anthropic.Anthropic(api_key=self._api_key)

    def complete(self, prompt: BuiltPrompt, max_tokens: int = 512) -> LLMResponse:
        system = [b.to_anthropic_block() for b in prompt.system_blocks]
        resp = self._client.messages.create(
            model=prompt.model,
            max_tokens=max_tokens,
            system=system,
            messages=[{"role": "user", "content": prompt.task_text}],
        )
        usage = resp.usage
        in_tok = int(getattr(usage, "input_tokens", 0) or 0)
        cc_tok = int(getattr(usage, "cache_creation_input_tokens", 0) or 0)
        cr_tok = int(getattr(usage, "cache_read_input_tokens", 0) or 0)
        text = "".join(
            getattr(block, "text", "") for block in resp.content if getattr(block, "type", "") == "text"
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
        return self.complete(prompt, max_tokens=1)


@dataclass
class FakeLLMClient:
    """Deterministic recorded-response fake with realistic prompt cache accounting."""

    responses: dict[str, str] = field(default_factory=dict)
    _seen_prefixes: set[str] = field(default_factory=set, repr=False)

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
            model=prompt.model,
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
        if prompt.role == "qa":
            return "ACCEPTANCE_TESTS_OK: generated blind from ratified design slice."
        if prompt.role == "developer":
            return "PATCH_APPLIED: implemented change within allowed writable paths."
        if prompt.role == "manager":
            return '{"verdict": "pass", "clause_id": "P-1", "reason": "verified against trace"}'
        return "OK"


def _deterministic_blind_summary(task_text: str) -> str:
    """Offline blind summary synthesizer that reads ONLY the source snippet in task_text."""
    low = task_text.lower()
    if "def with_backoff" in low:
        if "max_attempts: int = 5" in low or "max_attempts = 5" in low or "range(5)" in low:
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


def make_llm_client(offline: bool = False) -> LLMClient:
    if offline or not os.environ.get("ANTHROPIC_API_KEY"):
        return FakeLLMClient()
    return AnthropicLLMClient()
