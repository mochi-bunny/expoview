"""Central configuration for paths, pinned models, TTLs, and budgets."""

from __future__ import annotations

from dataclasses import dataclass, field
from pathlib import Path

# Pinned one model per role because prompt caches are per model (docs/03_prompt_caching.md).
DEFAULT_MODELS: dict[str, str] = {
    "blind_summary": "claude-haiku-5-5",
    "drift_check": "claude-haiku-5-5",
    "qa": "claude-sonnet-5-6",
    "developer": "claude-sonnet-5-6",
    "manager": "claude-sonnet-5-6",
    "designer": "claude-sonnet-5-6",
    "researcher": "claude-sonnet-5-6",
}

PROVIDERS: tuple[str, ...] = ("anthropic", "claude-code", "gemini", "sarvam", "opencode")
PROVIDER_HELP = (
    "anthropic: ANTHROPIC_API_KEY; claude-code: local Claude Code login; "
    "gemini: GEMINI_API_KEY; sarvam: SARVAM_API_KEY; "
    "opencode: the local opencode CLI and whatever provider it is configured with"
)

# Prompts name a Claude model per role; the gemini provider uses the matching tier instead.
# Both are stable models with a free tier. Values: (model, thinking level).
GEMINI_MODELS: dict[str, tuple[str, str]] = {
    "claude-haiku-5-5": ("gemini-3.5-flash-lite", "MINIMAL"),
    "claude-sonnet-5-6": ("gemini-3.8-flash", "LOW"),
}

# Paid-tier USD per 1M tokens: (input, cached input, output including thinking). On the free
# tier nothing is charged. gemini-3.8-flash is listed at its price from 2027-01-01.
GEMINI_PRICING_PER_MTOK: dict[str, tuple[float, float, float]] = {
    "gemini-3.5-flash-lite": (0.30, 0.03, 2.50),
    "gemini-3.8-flash": (1.50, 0.15, 7.50),
}

# The sarvam provider's match for each Claude model. In our tests the conversations model was more
# reliable for summaries and drift checks; sarvam-105b sometimes wrote until it was cut off.
SARVAM_MODELS: dict[str, str] = {
    "claude-haiku-5-5": "sarvam-105b-conversations",
    "claude-sonnet-5-6": "sarvam-105b",
}
# sarvam-105b-conversations reads 32K tokens. Longer prompts go to sarvam-105b, which reads 128K.
SARVAM_LONG_PROMPT_CHARS = 70_000

# As above. Sarvam charges in rupees (10, 0.25 and 25 per 1M tokens, introductory pricing until
# the end of 2026), so these dollar figures are approximate.
SARVAM_PRICING_PER_MTOK: dict[str, tuple[float, float, float]] = {
    "sarvam-105b": (0.11, 0.003, 0.28),
    "sarvam-105b-conversations": (0.11, 0.003, 0.28),
}

DEFAULT_CACHE_TTLS: dict[str, str] = {
    "policy": "1h",
    "design": "1h",
    "structure": "5m",
}

# Approximate per-1M-token USD prices used only for trace cost estimates.
MODEL_PRICING_PER_MTOK: dict[str, tuple[float, float, float]] = {
    # (input, cache_read, cache_write)
    "claude-haiku-5-5": (0.80, 0.08, 1.00),
    "claude-sonnet-5-6": (3.00, 0.30, 3.75),
}

# Role memory size cap (~1.5k-2k tokens -> ~6500 chars conservative cap).
ROLE_MEMORY_CHAR_CAP = 6500
ROLE_MEMORY_MAX_PROPOSALS_PER_TASK = 2
ROLE_MEMORY_EXPIRY_RUNS = 20

# Above this, module and package summaries see signatures instead of full function bodies.
CONTAINER_SOURCE_CHAR_CAP = 60_000
# Even as outlines, a very large package is cut to this size, shared equally between its files.
CONTAINER_OUTLINE_CHAR_CAP = 200_000

# Precedence order for review states (highest wins; matches docs/01_design_note.md s10).
STATE_PRECEDENCE: tuple[str, ...] = (
    "needs_correction",
    "unverified",
    "contested",
    "created",
    "edited",
    "deleted",
    "renamed",
    "stale",
    "accepted",
)

# GitHub Primer colour tokens shared with extension/package.json and viewer/.
PRIMER_STATE_COLORS: dict[str, dict[str, str]] = {
    "needs_correction": {
        "badge": "!",
        "octicon": "x-circle",
        "light": "#d1242f",
        "dark": "#f85149",
        "token": "danger.fg",
    },
    "unverified": {
        "badge": "?",
        "octicon": "question",
        "light": "#bc4c00",
        "dark": "#db6d28",
        "token": "severe.fg",
    },
    "contested": {
        "badge": "C",
        "octicon": "comment-discussion",
        "light": "#bf3989",
        "dark": "#db61a2",
        "token": "sponsors.fg",
    },
    "created": {
        "badge": "A",
        "octicon": "diff-added",
        "light": "#1a7f37",
        "dark": "#3fb950",
        "token": "success.fg",
    },
    "edited": {
        "badge": "M",
        "octicon": "diff-modified",
        "light": "#9a6700",
        "dark": "#d29922",
        "token": "attention.fg",
    },
    "deleted": {
        "badge": "D",
        "octicon": "diff-removed",
        "light": "#d1242f",
        "dark": "#f85149",
        "token": "danger.fg",
    },
    "renamed": {
        "badge": "R",
        "octicon": "diff-renamed",
        "light": "#59636e",
        "dark": "#9198a1",
        "token": "fg.muted",
    },
    "stale": {
        "badge": "S",
        "octicon": "sync",
        "light": "#0969da",
        "dark": "#4493f8",
        "token": "accent.fg",
    },
    "accepted": {
        "badge": "✓",
        "octicon": "check-circle",
        "light": "#8250df",
        "dark": "#a371f7",
        "token": "done.fg",
    },
}


@dataclass(frozen=True)
class EngineConfig:
    """Immutable configuration resolved for a target repository."""

    repo_root: Path
    design_version: str = "v1"
    harness_version: str = "h1"
    models: dict[str, str] = field(default_factory=lambda: dict(DEFAULT_MODELS))
    cache_ttls: dict[str, str] = field(default_factory=lambda: dict(DEFAULT_CACHE_TTLS))
    prompt_version_is: str = "is-v6"  # bump whenever the prompt changes
    offline: bool = False
    provider: str = "anthropic"  # one of PROVIDERS; ignored when offline
    only: str = ""  # analyse just this folder or file, relative to repo_root
    viewer_dir: Path | None = None  # where the viewer's static files are; resolved if left unset
    prompt_version_container: str = "is-container-v2"
    prompt_version_drift: str = "drift-v1"
    summary_workers: int = 4  # parallel model calls; offline runs use 1 to stay deterministic
    max_developer_retries: int = 3
    duplicate_similarity_threshold: float = 0.72
    excluded_dirs: tuple[str, ...] = (
        ".git",
        ".review",
        ".venv",
        "__pycache__",
        "node_modules",
        "tests",
    )

    @property
    def review_dir(self) -> Path:
        return self.repo_root / ".review"

    @property
    def cache_dir(self) -> Path:
        return self.review_dir / "cache"

    @property
    def scope_path(self) -> Path:
        """Records which part of the project the latest analysis covered. Empty means all of it."""
        return self.cache_dir / "scope.txt"

    @property
    def index_db_path(self) -> Path:
        return self.cache_dir / "index.db"

    @property
    def loop_db_path(self) -> Path:
        return self.cache_dir / "loop.db"

    @property
    def ought_dir(self) -> Path:
        return self.review_dir / "ought"

    @property
    def policy_path(self) -> Path:
        """Optional product rules, written by a person."""
        return self.review_dir / "policy.md"

    @property
    def design_dir(self) -> Path:
        """One folder per product design conversation."""
        return self.review_dir / "design"

    @property
    def agents_dir(self) -> Path:
        return self.review_dir / "agents"

    @property
    def acceptance_path(self) -> Path:
        return self.review_dir / "acceptance.json"

    @property
    def feedback_path(self) -> Path:
        return self.review_dir / "feedback.json"

    @property
    def structure_path(self) -> Path:
        return self.review_dir / "structure.yaml"

    @property
    def harness_path(self) -> Path:
        return self.review_dir / "harness.yaml"

    @property
    def serve_data_dir(self) -> Path:
        """The JSON the review server reads and re-exports while it is up."""
        return self.cache_dir / "api_export"

    def path_map(self) -> dict[str, str]:
        """Every path a host tool may need, as strings, for `revsurf paths`."""
        return {
            "repo_root": str(self.repo_root),
            "review_dir": str(self.review_dir),
            "cache_dir": str(self.cache_dir),
            "scope": str(self.scope_path),
            "index_db": str(self.index_db_path),
            "loop_db": str(self.loop_db_path),
            "export_dir": str(self.cache_dir / "export"),
            "serve_data_dir": str(self.serve_data_dir),
            "ought_dir": str(self.ought_dir),
            "policy": str(self.policy_path),
            "design_dir": str(self.design_dir),
            "agents_dir": str(self.agents_dir),
            "acceptance": str(self.acceptance_path),
            "feedback": str(self.feedback_path),
            "structure": str(self.structure_path),
            "harness": str(self.harness_path),
        }
