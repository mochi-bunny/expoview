"""Compute per-node review states and precedence per docs/01_design_note.md s01 & s10."""

from __future__ import annotations

from revsurf.config import STATE_PRECEDENCE
from revsurf.graph.build import CodeGraph
from revsurf.model.types import (
    AcceptanceRecord,
    CoverageItem,
    CoverageSummary,
    ReviewReason,
    ReviewStateName,
    ReviewStateRecord,
    SummaryRecord,
)
from revsurf.state.staleness import find_stale_nodes


def pick_highest_precedence(states: set[ReviewStateName]) -> ReviewStateName:
    for candidate in STATE_PRECEDENCE:
        if candidate in states:
            return candidate  # type: ignore[return-value]
    return "unverified"


def summarize_coverage(items: list[CoverageItem], node_id: str) -> CoverageSummary:
    acc_pass = acc_fail = dev_pass = dev_fail = 0
    for item in items:
        if item.node_id != node_id:
            continue
        if item.origin == "acceptance":
            if item.passed:
                acc_pass += 1
            else:
                acc_fail += 1
        else:
            if item.passed:
                dev_pass += 1
            else:
                dev_fail += 1
    return CoverageSummary(
        acceptance_passing=acc_pass,
        acceptance_failing=acc_fail,
        developer_passing=dev_pass,
        developer_failing=dev_fail,
    )


def compute_review_states(
    run_id: str,
    graph: CodeGraph,
    is_summaries: dict[str, SummaryRecord],
    ought_summaries: dict[str, SummaryRecord],
    acceptance: dict[str, AcceptanceRecord],
    coverage: list[CoverageItem],
    layer_violation_nodes: dict[str, list[ReviewReason]] | None = None,
    duplicate_nodes: dict[str, list[ReviewReason]] | None = None,
) -> list[ReviewStateRecord]:
    """Compute ReviewStateRecord for every node, then roll up highest precedence to parents."""
    stale_ids = find_stale_nodes(graph, acceptance)
    layer_map = layer_violation_nodes or {}
    dup_map = duplicate_nodes or {}

    raw_states: dict[str, set[ReviewStateName]] = {}
    raw_reasons: dict[str, list[ReviewReason]] = {}

    for nid in sorted(graph.nodes):
        node = graph.nodes[nid]
        states: set[ReviewStateName] = set()
        reasons: list[ReviewReason] = []

        acc = acceptance.get(nid)
        is_sum = is_summaries.get(nid)
        ought_sum = ought_summaries.get(nid)
        cov = summarize_coverage(coverage, nid)

        # 1. Structure / layer violations
        for r in layer_map.get(nid, []):
            states.add("needs_correction")
            reasons.append(r)

        # 2. Near-duplicate warning (informational unless paired with structure clause)
        for r in dup_map.get(nid, []):
            reasons.append(r)

        # 3. Divergence between blind IS summary and ratified OUGHT summary
        if is_sum and ought_sum and is_sum.diverges:
            states.add("needs_correction")
            reasons.append(
                ReviewReason(
                    kind="diverges",
                    detail=is_sum.divergence_detail or "blind IS summary diverges from OUGHT",
                )
            )

        # 4. Acceptance test failures
        for item in coverage:
            if item.node_id == nid and item.origin == "acceptance" and not item.passed:
                states.add("needs_correction")
                reasons.append(
                    ReviewReason(
                        kind="acceptance_failing",
                        detail=f"Acceptance test failed: {item.test_id}",
                        test_id=item.test_id,
                    )
                )

        # 5. Contested state
        if acc and acc.contested:
            states.add("contested")
            reasons.append(
                ReviewReason(
                    kind="contested",
                    detail=acc.contested_reason or "Reviewers contested this node's summary",
                )
            )

        # 6. Coverage check: function nodes with no acceptance tests are unverified
        if node.kind == "function":
            if cov.total_tests == 0:
                states.add("unverified")
                reasons.append(
                    ReviewReason(
                        kind="no_eval_coverage",
                        detail="No acceptance or developer tests cover this node",
                    )
                )
            elif cov.acceptance_total == 0 and cov.developer_total > 0:
                states.add("unverified")
                reasons.append(
                    ReviewReason(
                        kind="developer_tests_only",
                        detail="Covered only by developer tests; no blind QA acceptance test",
                    )
                )

        # 7. Acceptance hash vs current content hash
        if acc is None:
            if node.kind == "function" and not states:
                states.add("created")
                reasons.append(ReviewReason(kind="unaccepted", detail="No acceptance record yet"))
        elif not acc.accepted_hash:
            pass  # contested without ever being accepted
        elif acc.accepted_hash != node.content_hash:
            states.add("edited")
            reasons.append(
                ReviewReason(
                    kind="content_changed",
                    detail="Content hash differs from accepted hash",
                )
            )
        elif nid in stale_ids:
            states.add("stale")
            reasons.append(
                ReviewReason(
                    kind="stale_dependency",
                    detail="A dependency changed after this node was accepted",
                )
            )
        elif not states:
            states.add("accepted")
            reasons.append(
                ReviewReason(kind="accepted", detail="Content hash matches accepted hash")
            )

        # A file, class or folder with nothing of its own is decided after the roll-up below,
        # from what it contains. "accepted" only ever comes from a person's acceptance record.

        raw_states[nid] = states
        raw_reasons[nid] = reasons

    # Bottom-up roll-up for parent modules/classes (highest precedence wins).
    depth_sorted = sorted(
        graph.nodes.keys(),
        key=lambda x: (x.count("."), x.count(":")),
        reverse=True,
    )
    for nid in depth_sorted:
        for child in graph.children_of(nid):
            child_winner = pick_highest_precedence(raw_states[child.node_id])
            if child_winner != "accepted":  # anything still to review shows on its parent
                raw_states[nid].add(child_winner)
        # An accepted parent with something unreviewed inside is not fully accepted.
        if len(raw_states[nid]) > 1 and "accepted" in raw_states[nid]:
            raw_states[nid].discard("accepted")
        if not raw_states[nid]:
            # Nobody accepted it and nothing inside needs attention. If everything inside was
            # accepted, so is the container; otherwise, as with an empty file, it is new.
            children = graph.children_of(nid)
            if children and all(
                pick_highest_precedence(raw_states[c.node_id]) == "accepted" for c in children
            ):
                raw_states[nid].add("accepted")
                raw_reasons[nid].append(
                    ReviewReason(kind="accepted", detail="Everything inside it was accepted")
                )
            else:
                raw_states[nid].add("created")
                raw_reasons[nid].append(
                    ReviewReason(kind="unaccepted", detail="No acceptance record yet")
                )

    records: list[ReviewStateRecord] = []
    for nid in sorted(graph.nodes):
        ordered_states = tuple(
            s for s in STATE_PRECEDENCE if s in raw_states[nid]
        )
        winner = pick_highest_precedence(raw_states[nid])
        records.append(
            ReviewStateRecord(
                run_id=run_id,
                node_id=nid,
                state=winner,
                reasons=tuple(raw_reasons[nid]),
                all_states=ordered_states,  # type: ignore[arg-type]
            )
        )
    return records
