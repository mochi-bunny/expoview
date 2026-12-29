"""The product design workflow: who decides, what the agents can see, and what approval changes."""

from __future__ import annotations

import json
from collections.abc import Callable
from dataclasses import replace
from pathlib import Path
from typing import Any
from unittest import mock

import pytest

from revsurf.agents.design import DesignSession, srs_behaviour
from revsurf.agents.llm import ClaudeCodeLLMClient, FakeLLMClient, LLMError, LLMResponse
from revsurf.agents.prompts.builder import BuiltPrompt
from revsurf.config import EngineConfig
from revsurf.pipeline import analyse_repository, run_design_workflow
from revsurf.store.repo_files import load_ought_entries

OLD = "`total(n)` returns twice the number."
SRS = """# SRS: Discounts
## Functional Requirements
| R1 | F1 | A code lowers the price | Test |
## Behaviour to Approve
<!-- node: shop.price:total -->
### total
`total(n, code)` returns twice the number, less the discount.

<!-- node: shop.price:discount -->
### discount
`discount(code)` returns a whole
percentage from 0 to 50.
"""
PLAN = {
    "tasks": [
        {"id": "T1", "item": "shop.price:total", "objective": "Use it", "after": ["T2"]},
        {"id": "T2", "item": "shop.price:discount", "objective": "Add it", "requirements": ["R1"]},
    ],
    "concerns": ["Check rounding."],
}


def feature(status: str = "proposed", **extra: str) -> dict[str, str]:
    base = {"id": "F1", "name": "Codes", "description": "Enter a code.", "fit": "fits"}
    return {**base, "fit_reason": "ok", "status": status, **extra}


def reply(*features: dict[str, str], research: tuple[str, ...] = ()) -> str:
    return json.dumps({"message": "Hello.", "features": features, "research": research})


def finding(**extra: Any) -> str:
    item = {
        "feature": "F1",
        "exists": "no",
        "summary": "Nothing like it.",
        "changes": [{"action": "modify", "item": "shop.price:total", "instructions": "Take code."}],
        "breaks": [{"item": "shop.ghost:gone", "why": "It calls total."}],
        **extra,
    }
    return json.dumps({"findings": [item]})


@pytest.fixture
def repo(tmp_path: Path) -> Path:
    files = {
        "shop/price.py": "SECRET_BODY = 1\n\n\ndef total(n):\n    return n * 2\n",
        "shop/cart.py": (
            "from shop.price import total\n\n\ndef checkout(n):\n    return total(n)\n"
        ),
        ".env": "KEY=TOPSECRET\n",
        ".review/policy.md": "Prices are whole numbers.\n",
        ".review/ought/shop.md": (
            "Design-Version: v1\nRatified-By: Ana\n\n# Shop\n\n<!-- node: shop.price:total -->\n"
            f"## total\n{OLD}\n\n<!-- node: shop.cart:checkout -->\n## checkout\nTotals it.\n"
        ),
        ".review/structure.yaml": 'version: "v1"\nwritable_paths:\n  shop: ["shop"]\n',
    }
    for rel, text in files.items():
        (tmp_path / "repo" / rel).parent.mkdir(parents=True, exist_ok=True)
        (tmp_path / "repo" / rel).write_text(text)
    return tmp_path / "repo"


class Run:
    """Plays the user and the agents. A reply that is an exception is raised instead."""

    def __init__(self, repo: Path, tools: Callable[..., None] | None = None) -> None:
        self.repo, self.tools = repo, tools
        self.prompts: list[BuiltPrompt] = []
        self.said: list[str] = []

    def __call__(
        self, typed: list[str], replies: dict[str, list[Any]], idea: str = ""
    ) -> DesignSession:
        lines = iter(typed)
        base: Any = ClaudeCodeLLMClient if self.tools else object
        outer = self

        def answer(prompt: BuiltPrompt) -> LLMResponse:
            outer.prompts.append(prompt)
            text = replies[prompt.role].pop(0)
            if isinstance(text, Exception):
                raise text
            return replace(FakeLLMClient().complete(prompt), text=text)

        class Scripted(base):  # type: ignore[misc]
            def __init__(self) -> None:
                pass

            def model_label(self, model: str) -> str:
                return model

            def complete(self, prompt: BuiltPrompt, max_tokens: int = 512) -> LLMResponse:
                return answer(prompt)

        def with_tools(prompt, specs, call, **_):  # type: ignore[no-untyped-def]
            assert outer.tools
            by_name = {s.name: s for s in specs}
            outer.tools(by_name, lambda name, **args: call(by_name[name], args))
            return answer(prompt)

        with (
            mock.patch("revsurf.pipeline.make_llm_client", lambda *_: Scripted()),
            mock.patch("revsurf.agents.roles.design.run_with_agent_sdk", with_tools),
        ):
            session = run_design_workflow(
                EngineConfig(repo_root=self.repo),
                name="codes",
                idea=idea,
                reviewer="Ben",
                ask=lambda _: next(lines, None),
                say=self.said.append,
            )
        assert not any(replies.values()), replies  # every planned call was made
        return session

    def text(self, role: str) -> str:
        return "\n".join(
            "\n".join([*(b.text for b in p.system_blocks), p.task_text])
            for p in self.prompts
            if p.role == role
        )


def code_files(repo: Path) -> dict[Path, str]:
    return {p: p.read_text() for p in repo.rglob("*.py")}


def test_idea_becomes_an_approved_srs_and_an_ordered_plan(repo: Path) -> None:
    run = Run(repo)
    before = code_files(repo)
    session = run(
        ["yes, build that", "/draft", "/approve", "yes"],
        {
            "designer": [
                reply(feature(), research=("F1",)),
                reply(feature()),
                reply(feature("agreed")),
            ],
            "researcher": [finding()],
            "design_document": ["# Design: Codes"],
            "srs": [SRS],
            "manager_plan": [json.dumps(PLAN)],
        },
        idea="Discount codes",
    )
    folder = repo / ".review" / "design" / "codes"
    assert session.stage == "planned"
    assert code_files(repo) == before
    # The research file has the instructions, plus what the engine worked out itself.
    notes = (folder / "research" / "F1.md").read_text()
    assert "**Modify** `shop.price:total`: Take code." in notes
    assert "## Code That Uses What Changes\n- `shop.cart:checkout`" in notes
    assert "`shop.ghost:gone` could not be found" in notes
    assert "Take code." in run.text("designer")  # the designer got the findings
    # Approved text replaces the old design in place, and new text goes to its own file.
    designs = load_ought_entries(repo / ".review" / "ought")
    assert designs["shop.price:total"].text.endswith("less the discount.")
    assert designs["shop.price:total"].source_file == "shop.md"
    assert designs["shop.cart:checkout"].text == "Totals it."
    assert designs["shop.price:discount"].text.endswith("a whole percentage from 0 to 50.")
    assert designs["shop.price:discount"].ratified_by == ("Ben",)
    assert f"now: {OLD}" in "\n".join(run.said)  # the user saw what would change
    # The manager got the approved SRS. Tasks come out in working order.
    assert SRS.strip() in run.text("manager_plan")
    tasks = json.loads((folder / "tasks.json").read_text())["tasks"]
    assert [t["item"] for t in tasks] == ["shop.price:discount", "shop.price:total"]
    plan = (folder / "plan.md").read_text()
    assert "revsurf loop shop.price:discount . --provider" in plan
    assert str(repo) not in plan and "Check rounding." in plan
    # A planned design is not planned twice, and the project can still be analysed.
    assert run([], {}).stage == "planned"
    analyse_repository(EngineConfig(repo_root=repo, offline=True))


def test_only_the_users_own_command_approves(repo: Path) -> None:
    run = Run(repo)
    designs = (repo / ".review/ought/shop.md").read_text()
    session = run(
        ["/approve", "I approve it", "/draft", "yes", "/approve", "no", "/approve", "y", "/quit"],
        {
            "designer": [reply(feature(), research=("F1",))] + [reply(feature("agreed"))] * 3,
            "researcher": [finding()],
            "design_document": ["# Design"],
            "srs": [SRS],
        },
        idea="Codes",
    )
    assert session.stage == "drafted"
    assert (repo / ".review/ought/shop.md").read_text() == designs
    assert not (repo / ".review/ought/codes.md").exists()


def test_designer_never_sees_code_and_researcher_sees_no_secrets(repo: Path) -> None:
    run = Run(repo)
    run(
        [],
        {
            "designer": [reply(feature(), research=("F1",)), reply(feature())],
            "researcher": [finding()],
        },
        idea="Codes",
    )
    assert "SECRET_BODY" in run.text("researcher")
    assert "SECRET_BODY" not in run.text("designer")
    assert "Prices are whole numbers." in run.text("designer")
    assert OLD in run.text("designer")
    assert "TOPSECRET" not in run.text("researcher")


def test_researcher_tools_only_read(repo: Path) -> None:
    def tools(specs: dict[str, Any], call: Callable[..., tuple[bool, str]]) -> None:
        assert set(specs) == {"search_code", "read_file", "find_links"}
        assert "shop/price.py:4: def total(n):" in call("search_code", text="DEF TOTAL")[1]
        assert call("search_code", text="TOPSECRET")[1] == "no matches"
        assert "Used by: shop.cart:checkout" in call("find_links", item="shop.price:total")[1]
        assert "return n * 2" in call("read_file", path="shop/price.py")[1]
        for bad in ("../outside.py", "/etc/hosts", ".env"):
            assert not call("read_file", path=bad)[0]

    run = Run(repo, tools)
    before = code_files(repo)
    replies = {"designer": [reply(feature(), research=("F1",)), reply(feature())]}
    run([], {**replies, "researcher": [finding()]}, idea="Codes")
    assert code_files(repo) == before


def test_agreed_features_are_researched_before_drafting(repo: Path) -> None:
    run = Run(repo)
    changed = feature("agreed", description="Enter two codes.")
    session = run(
        ["/draft", "allow two", "/draft", "/quit"],
        {
            "designer": [reply(feature("agreed"))] * 2 + [reply(changed)] * 2,
            "researcher": [finding(), finding()],
        },
        idea="Codes",
    )
    assert session.stage == "talking"  # each new finding goes to the user before any document
    assert session.researched == {"F1": "Enter two codes."}


@pytest.mark.parametrize(
    ("features", "said"),
    [
        ([feature()], "No feature is agreed"),
        ([feature("agreed", fit="conflicts", fit_reason="S-1")], "break a rule"),
    ],
)
def test_draft_needs_agreed_features_that_fit(repo: Path, features: Any, said: str) -> None:
    run = Run(repo)
    run(["/draft"], {"designer": [reply(*features)]}, idea="Codes")
    assert said in "\n".join(run.said)


def test_a_bad_srs_is_asked_for_again_and_cannot_be_approved(repo: Path) -> None:
    run = Run(repo)
    bad = SRS.replace("shop.price:discount", "elsewhere.x:f").replace("F1", "")
    session = run(
        ["/draft", "/approve"],
        {
            "designer": [reply(feature("agreed"), research=("F1",)), reply(feature("agreed"))],
            "researcher": [finding()],
            "design_document": ["# Design"],
            "srs": [bad, bad],
        },
        idea="Codes",
    )
    assert session.stage == "drafted"
    assert "outside the areas" in run.prompts[-1].task_text
    assert "cannot be approved yet" in "\n".join(run.said)


def test_failures_and_stops_lose_nothing(repo: Path) -> None:
    run = Run(repo)
    run(["again"], {"designer": [LLMError("busy"), "not json"]}, idea="Codes")
    session = run(["go on"], {"designer": [reply(feature())]})
    assert [m["text"] for m in session.messages] == ["Codes", "again", "go on", "Hello."]
    assert "busy" in "\n".join(run.said)


def test_srs_changed_after_approval_is_not_passed_on(repo: Path) -> None:
    run = Run(repo)
    session = run(
        ["/draft", "/approve", "yes"],
        {
            "designer": [reply(feature("agreed"), research=("F1",)), reply(feature("agreed"))],
            "researcher": [finding()],
            "design_document": ["# Design"],
            "srs": [SRS],
            "manager_plan": [LLMError("busy")],
        },
        idea="Codes",
    )
    assert session.stage == "approved"
    path = repo / ".review/design/codes/srs.md"
    path.write_text(SRS.replace("0 to 50", "0 to 90"))
    assert run([], {}).stage == "drafted"
    # The user's own edit counts once they approve it. A plan that skips an item is refused.
    short = json.dumps({"tasks": PLAN["tasks"][1:]})
    run(["/approve", "yes"], {"manager_plan": [short, json.dumps(PLAN)]})
    text = load_ought_entries(repo / ".review/ought")["shop.price:discount"].text
    assert "0 to 90" in text


def test_behaviour_ends_at_the_next_section() -> None:
    assert srs_behaviour(SRS + "\n## Extra\nNot approved.\n")["shop.price:discount"].endswith("50.")
