"""Who may run which tests in the agent loop, and who decides that a feature is finished."""

from __future__ import annotations

import json
import shutil
import sys
from collections.abc import Callable
from dataclasses import replace
from pathlib import Path
from typing import Any
from unittest import mock

import pytest

from revsurf.agents.llm import ClaudeCodeLLMClient, FakeLLMClient, LLMResponse
from revsurf.agents.loop import LoopResult
from revsurf.agents.prompts.builder import BuiltPrompt
from revsurf.config import EngineConfig
from revsurf.pipeline import run_task_loop

NODE = "shop.price:total"
GOOD = "def total(n):\n    return n * 2\n"
BAD = "def total(n):\n    return n * 3\n"
MARK = f"# revsurf: node={NODE}\n"
QA_TEST = f"from shop.price import total\n\n{MARK}def test_qa_double():\n    assert total(2) == 4\n"
PROPOSED = (
    f"from shop.price import total\n\n{MARK}def test_zero():\n    assert total(0) == 0, 'zero'\n"
)
Act = Callable[[Callable[..., tuple[bool, str]], int], None]


@pytest.fixture(params=["langgraph", "plain"])
def runner(request: pytest.FixtureRequest) -> Any:
    hidden = {} if request.param == "langgraph" else {"langgraph.checkpoint.sqlite": None}
    with mock.patch.dict(sys.modules, hidden):
        yield


@pytest.fixture
def repo(tmp_path: Path) -> Path:
    files = {
        "shop/__init__.py": "",
        "shop/price.py": BAD,
        "tests/developer/test_dev.py": f"{MARK}def test_dev():\n    pass\n",
        ".review/ought/shop.md": (
            "Design-Version: v1\nRatified-By: test\n\n# Ratified Design: shop\n\n"
            f"<!-- node: {NODE} -->\n## total\nReturns twice the number.\n"
        ),
        ".review/structure.yaml": 'version: "v1"\nwritable_paths:\n  shop: ["shop"]\n',
    }
    root = tmp_path / "repo"
    for rel, text in files.items():
        (root / rel).parent.mkdir(parents=True, exist_ok=True)
        (root / rel).write_text(text)
    return root


def run_loop(repo: Path, act: Act, review: str = "", **extra: Any) -> tuple[LoopResult, list[Any]]:
    """Run the loop with scripted replies. `act` plays the developer, try by try."""
    prompts: list[BuiltPrompt] = []
    replies = {
        "qa": QA_TEST,
        "test_review": review,
        "manager": '{"verdict": "pass", "clause_id": "P-1", "reason": "ok"}',
    }

    class Scripted(ClaudeCodeLLMClient):
        def __init__(self) -> None:
            self.fake = FakeLLMClient()

        def complete(self, prompt: BuiltPrompt, max_tokens: int = 512) -> LLMResponse:
            prompts.append(prompt)
            return replace(self.fake.complete(prompt, max_tokens), text=replies[prompt.role])

    tries = 0

    def developer(prompt, specs, call, *_, **__):  # type: ignore[no-untyped-def]
        nonlocal tries
        tries += 1
        prompts.append(prompt)
        tools = {s.name: s for s in specs}
        act(lambda name, **args: call(tools[name], args), tries)
        return FakeLLMClient().complete(prompt)

    with (
        mock.patch("revsurf.pipeline.make_llm_client", lambda *_: Scripted()),
        mock.patch("revsurf.agents.roles.developer.run_with_agent_sdk", developer),
    ):
        config = EngineConfig(repo_root=repo)
        res = run_task_loop(config, node_id=NODE, objective="Fix it", learn=False, **extra)
    return res, prompts


def decide(decision: str) -> str:
    return json.dumps({"decisions": [{"test": 1, "decision": decision, "reason": "because"}]})


def roles(res: LoopResult) -> list[str]:
    return [a.role for a in res.agent_runs]


def test_developer_runs_only_its_own_tests_and_qa_failures_come_back(
    repo: Path, runner: Any
) -> None:
    seen: list[str] = []

    def act(call: Callable[..., tuple[bool, str]], n: int) -> None:
        if n == 2:
            call("write_file", path="shop/price.py", content=GOOD)
        seen.append(call("run_tests")[1])

    res, prompts = run_loop(repo, act)
    # The code was wrong in try 1, but only QA's test could show it.
    assert seen == ["1 passed, 0 failed"] * 2
    assert roles(res) == ["qa", "developer", "developer", "manager"]
    assert (res.verdict, res.attempts) == ("pass", 2)
    assert list(res.try_failures[0]) == ["test_qa_shop_price_total::test_qa_double"]
    assert "test_qa_double" in [p for p in prompts if p.role == "developer"][1].task_text
    assert "test_dev" not in "".join(p.task_text for p in prompts if p.role == "qa")
    assert res.completed_steps == ["qa", "develop", "run_qa", "verify"]


def test_failed_developer_tests_come_back_before_qa_runs(repo: Path, runner: Any) -> None:
    def act(call: Callable[..., tuple[bool, str]], n: int) -> None:
        body = "assert False, 'mine'" if n == 1 else "pass"
        text = f"{MARK}def test_dev():\n    {body}\n"
        call("write_file", path="tests/developer/test_dev.py", content=text)
        call("write_file", path="shop/price.py", content=BAD if n == 1 else GOOD)

    res, _ = run_loop(repo, act)
    assert list(res.try_failures[0]) == ["test_dev::test_dev"]  # QA's failing test did not run
    assert (res.verdict, res.attempts) == ("pass", 2)


def test_approved_test_joins_qas_and_must_pass(repo: Path, runner: Any) -> None:
    def act(call: Callable[..., tuple[bool, str]], n: int) -> None:
        if n == 1:
            assert call("propose_qa_test", content=PROPOSED, reason="twice zero is zero")[0]
            assert not call("propose_qa_test", content=PROPOSED, reason="again")[0]
            call("write_file", path="shop/price.py", content="def total(n):\n    return n + 2\n")
        else:
            call("write_file", path="shop/price.py", content=GOOD)

    res, prompts = run_loop(repo, act, decide("approve"))
    assert roles(res) == ["qa", "developer", "test_review", "developer", "manager"]
    review = next(p for p in prompts if p.role == "test_review")
    assert "0 passed, 1 failed" in review.task_text  # the manager saw it run first
    assert "Returns twice the number" in review.system_blocks[1].text
    # n + 2 passes QA's own test, so only the approved test caught it.
    assert list(res.try_failures[0]) == ["test_proposed_shop_price_total_1::test_zero"]
    assert "+++ b/tests/acceptance/test_proposed_shop_price_total_1.py" in res.changes
    assert "_proposed/" not in res.changes
    assert res.verdict == "pass"


@pytest.mark.parametrize("review", [decide("reject"), "not json", '{"decisions": []}'])
def test_test_that_is_not_approved_is_never_used(repo: Path, review: str) -> None:
    def act(call: Callable[..., tuple[bool, str]], n: int) -> None:
        call("write_file", path="shop/price.py", content=GOOD)
        wrong = PROPOSED.replace("== 0", "== 9")
        assert call("propose_qa_test", content=wrong, reason="a guess")[0]

    res, prompts = run_loop(repo, act, review)
    assert (res.verdict, res.attempts) == ("pass", 1)
    assert "test_proposed" not in res.changes
    assert "test_zero: rejected" in prompts[-1].task_text


def test_unusable_proposals_are_refused(repo: Path) -> None:
    def act(call: Callable[..., tuple[bool, str]], n: int) -> None:
        call("write_file", path="shop/price.py", content=GOOD)
        for bad in ("def test_x(:", "x = 1\n", "def test_x(tmp_path):\n    pass\n"):
            assert not call("propose_qa_test", content=bad, reason="r")[0]
        for i in range(4):
            ok = call("propose_qa_test", content=f"def test_{i}():\n    pass\n", reason="r")[0]
            assert ok == (i < 3)

    res, _ = run_loop(repo, act, "{}")
    assert len(res.proposals) == 3


@pytest.mark.parametrize("broken", ["developer", "qa"])
def test_manager_cannot_pass_if_either_suite_fails(repo: Path, broken: str) -> None:
    def act(call: Callable[..., tuple[bool, str]], n: int) -> None:
        call("write_file", path="shop/price.py", content=BAD if broken == "qa" else GOOD)
        if broken == "developer":
            text = f"{MARK}def test_dev():\n    assert False\n"
            call("write_file", path="tests/developer/test_dev.py", content=text)

    res, prompts = run_loop(repo, act)
    assert (res.verdict, res.clause_id, res.attempts) == ("fail", "P-TESTS", 3)
    text = prompts[-1].task_text
    assert f"developer_tests_passed={broken != 'developer'}" in text
    assert f"qa_tests_passed={broken != 'qa'}" in text


def test_interrupted_review_continues_with_the_proposal(repo: Path, runner: Any) -> None:
    def act(call: Callable[..., tuple[bool, str]], n: int) -> None:
        call("write_file", path="shop/price.py", content=GOOD)
        call("propose_qa_test", content=PROPOSED, reason="twice zero is zero")

    with (
        mock.patch("revsurf.agents.loop.run_test_review", side_effect=KeyboardInterrupt),
        pytest.raises(KeyboardInterrupt),
    ):
        run_loop(repo, act)
    res, prompts = run_loop(repo, act, decide("approve"))
    assert (res.resumed_at, res.verdict) == ("review_tests", "pass")
    assert [p.role for p in prompts] == ["test_review", "manager"]  # nothing was repeated
    assert "test_proposed_shop_price_total_1.py" in res.changes
    shutil.rmtree(repo)


HELPER = (
    "def round_money(value):\n    total = value * 100\n    total = int(total + 0.5)\n"
    "    if total < 0:\n        raise ValueError('negative')\n    return total / 100\n"
)


def test_manager_fails_work_that_copies_existing_code(repo: Path) -> None:
    (repo / "shop" / "money.py").write_text(HELPER)
    copy = HELPER.replace("round_money", "round_cash")

    def act(call: Callable[..., tuple[bool, str]], n: int) -> None:
        call("write_file", path="shop/price.py", content=f"{GOOD}\n\n{copy}")

    res, prompts = run_loop(repo, act)
    assert (res.verdict, res.clause_id, res.attempts) == ("fail", "U-DRY", 3)
    assert "reuse_violations=1" in prompts[-1].task_text
    found = [f"{k} {v}" for k, v in res.try_failures[0].items() if k.startswith("U-DRY")]
    assert len(found) == 1 and "round_cash" in found[0] and "round_money" in found[0]


def test_each_role_gets_only_its_own_package(repo: Path) -> None:
    def act(call: Callable[..., tuple[bool, str]], n: int) -> None:
        assert call("write_file", path="shop/price.py", content=GOOD)[0]
        assert not call("write_file", path="tests/acceptance/x.py", content="")[0]

    res, prompts = run_loop(repo, act)
    assert res.verdict == "pass"
    qa = next(p for p in prompts if p.role == "qa")
    qa_text = "".join(b.text for b in qa.system_blocks) + qa.task_text
    assert "return n" not in qa_text and "test_dev" not in qa_text and not qa.tools
    dev = next(p for p in prompts if p.role == "developer")
    dev_text = "".join(b.text for b in dev.system_blocks) + dev.task_text
    package = ("Returns twice the number", "## Structure Map", "## Utility Index", "test_qa_double")
    for part in package:
        assert part in dev_text
