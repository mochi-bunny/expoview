"""SQLite cache database matching docs/02_architecture.md section 3."""

from __future__ import annotations

import json
import sqlite3
from pathlib import Path

from revsurf.model.types import (
    AcceptanceRecord,
    AgentRunRecord,
    CoverageItem,
    Edge,
    MemoryEntry,
    MetricRecord,
    Node,
    ReviewReason,
    ReviewStateRecord,
    RunRecord,
    SummaryRecord,
    ToolCallRecord,
)

SCHEMA_SQL = """
CREATE TABLE IF NOT EXISTS runs (
    run_id TEXT PRIMARY KEY,
    commit_sha TEXT NOT NULL,
    design_version TEXT NOT NULL,
    harness_version TEXT NOT NULL,
    started_at TEXT NOT NULL,
    status TEXT NOT NULL,
    thread_id TEXT DEFAULT '',
    actions_run_url TEXT DEFAULT ''
);

CREATE TABLE IF NOT EXISTS nodes (
    node_id TEXT PRIMARY KEY,
    kind TEXT NOT NULL,
    path TEXT NOT NULL,
    qualname TEXT NOT NULL,
    parent_id TEXT,
    start_line INTEGER NOT NULL,
    end_line INTEGER NOT NULL,
    content_hash TEXT NOT NULL,
    lang TEXT NOT NULL,
    signature TEXT DEFAULT '',
    label TEXT DEFAULT ''
);

CREATE TABLE IF NOT EXISTS edges (
    src_id TEXT NOT NULL,
    dst_id TEXT NOT NULL,
    kind TEXT NOT NULL,
    weight INTEGER NOT NULL DEFAULT 1,
    PRIMARY KEY (src_id, dst_id, kind)
);

CREATE TABLE IF NOT EXISTS summaries (
    node_id TEXT NOT NULL,
    content_hash TEXT NOT NULL,
    kind TEXT NOT NULL,
    text TEXT NOT NULL,
    model TEXT NOT NULL,
    prompt_version TEXT NOT NULL,
    design_version TEXT DEFAULT '',
    ratified_by_json TEXT DEFAULT '[]',
    diverges INTEGER,
    divergence_detail TEXT DEFAULT '',
    PRIMARY KEY (node_id, content_hash, kind)
);

CREATE TABLE IF NOT EXISTS drift_checks (
    node_id TEXT NOT NULL,
    check_key TEXT NOT NULL,
    diverges INTEGER NOT NULL,
    detail TEXT NOT NULL,
    PRIMARY KEY (node_id, check_key)
);

CREATE TABLE IF NOT EXISTS acceptance (
    node_id TEXT PRIMARY KEY,
    accepted_hash TEXT NOT NULL,
    reviewer TEXT NOT NULL,
    accepted_at TEXT NOT NULL,
    contested INTEGER DEFAULT 0,
    contested_reason TEXT DEFAULT ''
);

CREATE TABLE IF NOT EXISTS review_state (
    run_id TEXT NOT NULL,
    node_id TEXT NOT NULL,
    state TEXT NOT NULL,
    reasons_json TEXT NOT NULL,
    all_states_json TEXT NOT NULL DEFAULT '[]',
    PRIMARY KEY (run_id, node_id)
);

CREATE TABLE IF NOT EXISTS metrics (
    run_id TEXT NOT NULL,
    node_id TEXT NOT NULL,
    metric TEXT NOT NULL,
    value REAL NOT NULL,
    PRIMARY KEY (run_id, node_id, metric)
);

CREATE TABLE IF NOT EXISTS coverage (
    node_id TEXT NOT NULL,
    test_id TEXT NOT NULL,
    origin TEXT NOT NULL,
    passed INTEGER NOT NULL,
    PRIMARY KEY (node_id, test_id, origin)
);

CREATE TABLE IF NOT EXISTS agent_runs (
    agent_run_id TEXT PRIMARY KEY,
    run_id TEXT NOT NULL,
    role TEXT NOT NULL,
    model TEXT NOT NULL,
    prefix_hash TEXT NOT NULL,
    input_tokens INTEGER NOT NULL,
    cache_creation_tokens INTEGER NOT NULL DEFAULT 0,
    cache_read_tokens INTEGER NOT NULL DEFAULT 0,
    cost REAL NOT NULL,
    task_node_id TEXT DEFAULT '',
    output TEXT DEFAULT ''
);

CREATE TABLE IF NOT EXISTS tool_calls (
    agent_run_id TEXT NOT NULL,
    seq INTEGER NOT NULL,
    tool TEXT NOT NULL,
    args_json TEXT NOT NULL,
    result_ref TEXT DEFAULT '',
    PRIMARY KEY (agent_run_id, seq)
);

CREATE TABLE IF NOT EXISTS memory_entries (
    entry_id TEXT PRIMARY KEY,
    role TEXT NOT NULL,
    agent_run_id TEXT NOT NULL,
    title TEXT NOT NULL,
    pattern TEXT NOT NULL,
    applies_to TEXT NOT NULL,
    source TEXT NOT NULL,
    evidence_ref TEXT NOT NULL,
    anchors_json TEXT NOT NULL,
    status TEXT NOT NULL,
    uses INTEGER NOT NULL DEFAULT 0,
    last_used_run TEXT DEFAULT '',
    file_version TEXT DEFAULT 'v1'
);

CREATE TABLE IF NOT EXISTS edge_overlays (
    run_id TEXT NOT NULL,
    overlay_name TEXT NOT NULL,
    src TEXT NOT NULL,
    dst TEXT NOT NULL,
    meta_json TEXT NOT NULL
);
"""


class ReviewDatabase:
    """SQLite-backed index store for nodes, edges, metrics, summaries, and traces."""

    def __init__(self, db_path: Path) -> None:
        self.db_path = db_path
        self.db_path.parent.mkdir(parents=True, exist_ok=True)
        # Generated results stay out of git, even in projects that do not ignore them.
        (self.db_path.parent / ".gitignore").write_text("*\n", encoding="utf-8")
        self._conn = sqlite3.connect(str(db_path))
        self._conn.row_factory = sqlite3.Row
        self._conn.executescript(SCHEMA_SQL)
        # Databases from before replies were saved lack this column.
        if "output" not in {r["name"] for r in self._conn.execute("PRAGMA table_info(agent_runs)")}:
            self._conn.execute("ALTER TABLE agent_runs ADD COLUMN output TEXT DEFAULT ''")
        self._conn.commit()

    def close(self) -> None:
        self._conn.close()

    def __enter__(self) -> ReviewDatabase:
        return self

    def __exit__(self, *_: object) -> None:
        self.close()

    def save_run(self, run: RunRecord) -> None:
        self._conn.execute(
            """
            INSERT OR REPLACE INTO runs
            (run_id, commit_sha, design_version, harness_version, started_at, status,
             thread_id, actions_run_url)
            VALUES (?, ?, ?, ?, ?, ?, ?, ?)
            """,
            (
                run.run_id,
                run.commit_sha,
                run.design_version,
                run.harness_version,
                run.started_at,
                run.status,
                run.thread_id,
                run.actions_run_url,
            ),
        )
        self._conn.commit()

    def get_run_ids(self) -> list[str]:
        """Every recorded run, oldest first."""
        rows = self._conn.execute("SELECT run_id FROM runs ORDER BY started_at, run_id")
        return [r["run_id"] for r in rows]

    def get_latest_run(self) -> RunRecord | None:
        row = self._conn.execute(
            "SELECT * FROM runs ORDER BY started_at DESC, run_id DESC LIMIT 1"
        ).fetchone()
        if not row:
            return None
        return RunRecord(
            run_id=row["run_id"],
            commit_sha=row["commit_sha"],
            design_version=row["design_version"],
            harness_version=row["harness_version"],
            started_at=row["started_at"],
            status=row["status"],
            thread_id=row["thread_id"] or "",
            actions_run_url=row["actions_run_url"] or "",
        )

    def replace_nodes_and_edges(self, nodes: list[Node], edges: list[Edge]) -> None:
        self._conn.execute("DELETE FROM nodes")
        self._conn.execute("DELETE FROM edges")
        self._conn.executemany(
            """
            INSERT INTO nodes
            (node_id, kind, path, qualname, parent_id, start_line, end_line,
             content_hash, lang, signature, label)
            VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)
            """,
            [
                (
                    n.node_id,
                    n.kind,
                    n.path,
                    n.qualname,
                    n.parent_id,
                    n.start_line,
                    n.end_line,
                    n.content_hash,
                    n.lang,
                    n.signature,
                    n.label,
                )
                for n in nodes
            ],
        )
        self._conn.executemany(
            "INSERT OR REPLACE INTO edges (src_id, dst_id, kind, weight) VALUES (?, ?, ?, ?)",
            [(e.src_id, e.dst_id, e.kind, e.weight) for e in edges],
        )
        self._conn.commit()

    def get_cached_summary(
        self, node_id: str, content_hash: str, kind: str
    ) -> SummaryRecord | None:
        row = self._conn.execute(
            "SELECT * FROM summaries WHERE node_id=? AND content_hash=? AND kind=?",
            (node_id, content_hash, kind),
        ).fetchone()
        if not row:
            return None
        diverges_val = row["diverges"]
        return SummaryRecord(
            node_id=row["node_id"],
            content_hash=row["content_hash"],
            kind=row["kind"],
            text=row["text"],
            model=row["model"],
            prompt_version=row["prompt_version"],
            design_version=row["design_version"] or "",
            ratified_by=tuple(json.loads(row["ratified_by_json"] or "[]")),
            diverges=None if diverges_val is None else bool(diverges_val),
            divergence_detail=row["divergence_detail"] or "",
        )

    def save_summaries(self, summaries: list[SummaryRecord]) -> None:
        self._conn.executemany(
            """
            INSERT OR REPLACE INTO summaries
            (node_id, content_hash, kind, text, model, prompt_version, design_version,
             ratified_by_json, diverges, divergence_detail)
            VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?)
            """,
            [
                (
                    s.node_id,
                    s.content_hash,
                    s.kind,
                    s.text,
                    s.model,
                    s.prompt_version,
                    s.design_version,
                    json.dumps(list(s.ratified_by)),
                    None if s.diverges is None else (1 if s.diverges else 0),
                    s.divergence_detail,
                )
                for s in summaries
            ],
        )
        self._conn.commit()

    def get_drift_check(self, node_id: str, check_key: str) -> tuple[bool, str] | None:
        row = self._conn.execute(
            "SELECT diverges, detail FROM drift_checks WHERE node_id=? AND check_key=?",
            (node_id, check_key),
        ).fetchone()
        return None if row is None else (bool(row["diverges"]), str(row["detail"]))

    def save_drift_check(self, node_id: str, check_key: str, diverges: bool, detail: str) -> None:
        self._conn.execute(
            "INSERT OR REPLACE INTO drift_checks (node_id, check_key, diverges, detail) "
            "VALUES (?, ?, ?, ?)",
            (node_id, check_key, int(diverges), detail),
        )
        self._conn.commit()

    def replace_acceptance(self, records: dict[str, AcceptanceRecord]) -> None:
        self._conn.execute("DELETE FROM acceptance")
        self._conn.executemany(
            """
            INSERT INTO acceptance
            (node_id, accepted_hash, reviewer, accepted_at, contested, contested_reason)
            VALUES (?, ?, ?, ?, ?, ?)
            """,
            [
                (
                    r.node_id,
                    r.accepted_hash,
                    r.reviewer,
                    r.accepted_at,
                    1 if r.contested else 0,
                    r.contested_reason,
                )
                for r in records.values()
            ],
        )
        self._conn.commit()

    def save_review_states(self, states: list[ReviewStateRecord]) -> None:
        self._conn.executemany(
            """
            INSERT OR REPLACE INTO review_state
            (run_id, node_id, state, reasons_json, all_states_json)
            VALUES (?, ?, ?, ?, ?)
            """,
            [
                (
                    st.run_id,
                    st.node_id,
                    st.state,
                    json.dumps(
                        [
                            {
                                "kind": r.kind,
                                "detail": r.detail,
                                "test_id": r.test_id,
                                "clause_id": r.clause_id,
                            }
                            for r in st.reasons
                        ],
                        sort_keys=True,
                    ),
                    json.dumps(list(st.all_states)),
                )
                for st in states
            ],
        )
        self._conn.commit()

    def get_review_states(self, run_id: str) -> dict[str, ReviewStateRecord]:
        rows = self._conn.execute(
            "SELECT * FROM review_state WHERE run_id=?",
            (run_id,),
        ).fetchall()
        out: dict[str, ReviewStateRecord] = {}
        for row in rows:
            reasons = tuple(
                ReviewReason(
                    kind=r["kind"],
                    detail=r["detail"],
                    test_id=r.get("test_id"),
                    clause_id=r.get("clause_id"),
                )
                for r in json.loads(row["reasons_json"] or "[]")
            )
            out[row["node_id"]] = ReviewStateRecord(
                run_id=row["run_id"],
                node_id=row["node_id"],
                state=row["state"],
                reasons=reasons,
                all_states=tuple(json.loads(row["all_states_json"] or "[]")),
            )
        return out

    def save_metrics(self, metrics: list[MetricRecord]) -> None:
        self._conn.executemany(
            """
            INSERT OR REPLACE INTO metrics (run_id, node_id, metric, value)
            VALUES (?, ?, ?, ?)
            """,
            [(m.run_id, m.node_id, m.metric, m.value) for m in metrics],
        )
        self._conn.commit()

    def save_edge_overlays(
        self,
        run_id: str,
        overlay_name: str,
        edges: list[tuple[str, str, dict[str, object]]],
    ) -> None:
        self._conn.execute(
            "DELETE FROM edge_overlays WHERE run_id=? AND overlay_name=?",
            (run_id, overlay_name),
        )
        self._conn.executemany(
            """
            INSERT INTO edge_overlays (run_id, overlay_name, src, dst, meta_json)
            VALUES (?, ?, ?, ?, ?)
            """,
            [
                (run_id, overlay_name, s, d, json.dumps(meta, sort_keys=True))
                for s, d, meta in edges
            ],
        )
        self._conn.commit()

    def get_overlay(self, run_id: str, overlay_name: str) -> dict[str, object]:
        rows = self._conn.execute(
            "SELECT node_id, value FROM metrics WHERE run_id=? AND metric=? ORDER BY node_id",
            (run_id, overlay_name),
        ).fetchall()
        if rows:
            return {"values": {r["node_id"]: r["value"] for r in rows}}
        erows = self._conn.execute(
            """
            SELECT src, dst, meta_json FROM edge_overlays
            WHERE run_id=? AND overlay_name=? ORDER BY src, dst
            """,
            (run_id, overlay_name),
        ).fetchall()
        edges = []
        for r in erows:
            meta = json.loads(r["meta_json"])
            entry = {"src": r["src"], "dst": r["dst"], **meta}
            edges.append(entry)
        return {"edges": edges}

    def replace_coverage(self, items: list[CoverageItem]) -> None:
        self._conn.execute("DELETE FROM coverage")
        self._conn.executemany(
            "INSERT OR REPLACE INTO coverage (node_id, test_id, origin, passed) "
            "VALUES (?, ?, ?, ?)",
            [(c.node_id, c.test_id, c.origin, 1 if c.passed else 0) for c in items],
        )
        self._conn.commit()

    def get_coverage(self) -> list[CoverageItem]:
        rows = self._conn.execute(
            "SELECT node_id, test_id, origin, passed FROM coverage ORDER BY node_id, test_id"
        ).fetchall()
        return [
            CoverageItem(
                node_id=r["node_id"],
                test_id=r["test_id"],
                origin=r["origin"],
                passed=bool(r["passed"]),
            )
            for r in rows
        ]

    def save_agent_run(self, ar: AgentRunRecord) -> None:
        self._conn.execute(
            """
            INSERT OR REPLACE INTO agent_runs
            (agent_run_id, run_id, role, model, prefix_hash, input_tokens,
             cache_creation_tokens, cache_read_tokens, cost, task_node_id, output)
            VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)
            """,
            (
                ar.agent_run_id,
                ar.run_id,
                ar.role,
                ar.model,
                ar.prefix_hash,
                ar.input_tokens,
                ar.cache_creation_tokens,
                ar.cache_read_tokens,
                ar.cost,
                ar.task_node_id,
                ar.output,
            ),
        )
        self._conn.execute("DELETE FROM tool_calls WHERE agent_run_id=?", (ar.agent_run_id,))
        self._conn.executemany(
            """
            INSERT INTO tool_calls (agent_run_id, seq, tool, args_json, result_ref)
            VALUES (?, ?, ?, ?, ?)
            """,
            [
                (
                    tc.agent_run_id,
                    tc.seq,
                    tc.tool,
                    json.dumps(tc.args, sort_keys=True),
                    tc.result_ref,
                )
                for tc in ar.tool_calls
            ],
        )
        self._conn.commit()

    def get_agent_runs(self, run_id: str) -> list[AgentRunRecord]:
        rows = self._conn.execute(
            "SELECT * FROM agent_runs WHERE run_id=? ORDER BY agent_run_id",
            (run_id,),
        ).fetchall()
        out: list[AgentRunRecord] = []
        for r in rows:
            trows = self._conn.execute(
                "SELECT * FROM tool_calls WHERE agent_run_id=? ORDER BY seq",
                (r["agent_run_id"],),
            ).fetchall()
            tool_calls = tuple(
                ToolCallRecord(
                    agent_run_id=tr["agent_run_id"],
                    seq=tr["seq"],
                    tool=tr["tool"],
                    args=json.loads(tr["args_json"] or "{}"),
                    result_ref=tr["result_ref"] or "",
                )
                for tr in trows
            )
            out.append(
                AgentRunRecord(
                    agent_run_id=r["agent_run_id"],
                    run_id=r["run_id"],
                    role=r["role"],
                    model=r["model"],
                    prefix_hash=r["prefix_hash"],
                    input_tokens=r["input_tokens"],
                    cache_creation_tokens=r["cache_creation_tokens"],
                    cache_read_tokens=r["cache_read_tokens"],
                    cost=r["cost"],
                    task_node_id=r["task_node_id"] or "",
                    tool_calls=tool_calls,
                    output=r["output"] or "",
                )
            )
        return out

    def save_memory_entry(self, entry: MemoryEntry) -> None:
        self._conn.execute(
            """
            INSERT OR REPLACE INTO memory_entries
            (entry_id, role, agent_run_id, title, pattern, applies_to, source,
             evidence_ref, anchors_json, status, uses, last_used_run, file_version)
            VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)
            """,
            (
                entry.entry_id,
                entry.role,
                entry.agent_run_id,
                entry.title,
                entry.pattern,
                entry.applies_to,
                entry.source,
                entry.evidence_ref,
                json.dumps(list(entry.anchors)),
                entry.status,
                entry.uses,
                entry.last_used_run,
                entry.file_version,
            ),
        )
        self._conn.commit()

    def get_memory_entries(self, role: str | None = None) -> list[MemoryEntry]:
        if role:
            rows = self._conn.execute(
                "SELECT * FROM memory_entries WHERE role=? ORDER BY entry_id", (role,)
            ).fetchall()
        else:
            rows = self._conn.execute("SELECT * FROM memory_entries ORDER BY entry_id").fetchall()
        return [
            MemoryEntry(
                entry_id=r["entry_id"],
                role=r["role"],
                agent_run_id=r["agent_run_id"],
                title=r["title"],
                pattern=r["pattern"],
                applies_to=r["applies_to"],
                source=r["source"],
                evidence_ref=r["evidence_ref"],
                anchors=tuple(json.loads(r["anchors_json"] or "[]")),
                status=r["status"],
                uses=r["uses"],
                last_used_run=r["last_used_run"] or "",
                file_version=r["file_version"] or "v1",
            )
            for r in rows
        ]

    # Storage interface methods referenced by docs/02_architecture.md
    def get_graph(self, scope: str = "root") -> tuple[list[Node], list[Edge]]:
        nrows = self._conn.execute("SELECT * FROM nodes ORDER BY node_id").fetchall()
        erows = self._conn.execute(
            "SELECT * FROM edges ORDER BY src_id, dst_id, kind"
        ).fetchall()
        all_nodes = [
            Node(
                node_id=r["node_id"],
                kind=r["kind"],
                path=r["path"],
                qualname=r["qualname"],
                parent_id=r["parent_id"],
                start_line=r["start_line"],
                end_line=r["end_line"],
                content_hash=r["content_hash"],
                lang=r["lang"],
                signature=r["signature"] or "",
                label=r["label"] or "",
            )
            for r in nrows
        ]
        all_edges = [
            Edge(src_id=r["src_id"], dst_id=r["dst_id"], kind=r["kind"], weight=r["weight"])
            for r in erows
        ]
        if scope == "root":
            return all_nodes, all_edges
        keep = {
            n.node_id
            for n in all_nodes
            if n.node_id == scope
            or n.node_id.startswith(f"{scope}.")
            or n.node_id.startswith(f"{scope}:")
        }
        return (
            [n for n in all_nodes if n.node_id in keep],
            [e for e in all_edges if e.src_id in keep and e.dst_id in keep],
        )

    def affected_by(self, node_id: str) -> list[str]:
        """Return transitive callers affected when node_id changes (recursive CTE)."""
        rows = self._conn.execute(
            """
            WITH RECURSIVE callers(id) AS (
                SELECT src_id FROM edges WHERE dst_id = ? AND kind IN ('calls', 'imports')
                UNION
                SELECT e.src_id FROM edges e
                JOIN callers c ON e.dst_id = c.id
                WHERE e.kind IN ('calls', 'imports')
            )
            SELECT DISTINCT id FROM callers WHERE id != ? ORDER BY id
            """,
            (node_id, node_id),
        ).fetchall()
        return [r["id"] for r in rows]
