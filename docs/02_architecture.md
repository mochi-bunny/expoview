# The Review Surface: Architecture, API and Data Model

How the engine, agents, database, API and charts fit together. Diagrams are Mermaid and render on GitHub and in VS Code’s markdown preview.

---

## 1. System overview

One engine computes everything. Every frontend reads the same JSON.

```mermaid
flowchart LR
    subgraph Local["Developer machine / CI runner"]
        CLI["Engine CLI<br/>(AST walk, hashing, metrics)"]
        AG["Agent runtime<br/>(manager loop + role agents)"]
        DB[("SQLite<br/>.review/cache/index.db<br/>(rebuildable)")]
        GIT[".review/ in git<br/>ought/*.md · acceptance.json<br/>structure.yaml · harness.yaml"]
        CLI --> AG
        CLI <--> DB
        AG --> DB
        CLI <--> GIT
    end

    EXP["JSON export<br/>(same shape as API)"]
    DB --> EXP

    EXP --> VSC["VS Code extension<br/>tree view + graph webview<br/>(postMessage)"]
    EXP --> SITE["Demo site<br/>GitHub Pages<br/>(static files)"]
    CLI --> CI["GitHub Actions<br/>check run + annotations"]
    CI --> SITE
```

| Store | Holds | Canonical? |
|---|---|---|
| `.review/` files in git | Ratified summaries, acceptance, structure map, harness profile, role memory (`agents/*.md`) | **Yes**: human-authored, ratified, or manager-verified |
| SQLite index | Nodes, edges, metrics, blind summaries, traces | No: rebuilt from code + git files |
| JSON export | Whatever the frontend needs for one run | No: generated per run |

---

## 2. Agent management

### What runs the agents

| Layer | Tool | Why |
|---|---|---|
| Orchestration (the “manager loop”) | **LangGraph** `StateGraph` with a SQLite checkpointer (`langgraph-checkpoint-sqlite`). Not LangChain: its agent wrappers are not used. | Routing is control flow, written as deterministic edges in code; no model decides what runs next. Checkpoints give crash resume, human-gate pauses (`interrupt`) and replay of past runs. |
| Blind roles (summary agent, QA) | **Anthropic Messages API, called directly** through a per-role prompt builder | The engine controls exactly which bytes reach the model, so blinding is enforced by construction. These roles need no filesystem tools. |
| Drift check | Messages API, one call per node that has a design | Compares the finished blind summary with the design, one requirement at a time. It never sees the code, and an unreadable answer is an error, not a match. |
| Developer agent | **Claude Agent SDK** with no built-in tools. It gets five in-process tools (list, read, edit, write, run tests) that check the structure map’s writable paths and write the trace. It works on a temporary copy; a person applies the resulting patch | It needs to edit files and run tests. Capabilities, not instructions, keep it in bounds. Acceptance tests are read-only to it. |
| Manager judgement calls (dispute review, policy citation) | Messages API with structured output (`{verdict, clause_id, reason}`) | A judgement step inside the loop, not the loop itself. |
| Tracing | Every model and tool call written to `agent_runs` / `tool_calls` | The manager reads traces, not self-reports. The same data feeds the demo site. |

Suggested models: Claude Haiku 5.5 for blind summaries (many, small, cheap); Claude Sonnet 5.6 for manager, QA and developer. Pin one model per role, because prompt caches are per model.

### Delegation loop

```mermaid
sequenceDiagram
    autonumber
    participant M as Manager loop (code)
    participant Q as QA agent (blind to code)
    participant D as Developer agent
    participant T as Test runner
    participant H as Human

    M->>Q: Ratified design slice + policy
    Q-->>M: Acceptance tests (tagged origin=acceptance)
    M->>D: Design + acceptance tests (read-only) + structure map + utility index
    loop until the engine's checks pass (up to 3 tries)
        D->>T: Run tests
        T-->>D: Results
    end
    D-->>M: Change + developer tests + claimed results
    M->>T: Re-run ALL tests itself
    M->>M: Structure diff + near-duplicate check
    alt passes
        M->>H: Hand to review surface
    else fails
        M-->>D: Failing test or violated clause id
    end

    opt Developer disputes a test
        D->>M: Modification request (test, proposed assertion, design ref)
        M->>M: Judge against design
        M->>Q: Revision request, design terms only (implementation reasoning stripped)
        M->>H: If design is ambiguous: proposed amendment (human ratifies)
    end
```

### Per-role prompt prefixes (cached)

Each role has its own byte-identical prefix. Blind roles never receive forbidden blocks: the prompt builder uses per-role allowlists, never “build everything, then delete”.

| Block (in order) | Manager / sub-manager | QA | Blind summary | Developer |
|---|---|---|---|---|
| Tools (sorted, fixed) | manager tools | none | none | edit + test tools |
| Role prompt + policy | ✅ (BP1, 1h) | ✅ (BP1, 1h) | ✅ (BP1, 1h) | ✅ (BP1, 1h) |
| Ratified design doc vN | ✅ (BP2, 1h) | ✅ (BP2, 1h) | ❌ **never** | slice only |
| Role memory `.review/agents/<role>.md` | own file | own file | ❌ none (or `style.md` only) | own file |
| Structure map + utility index | ✅ (BP3, 5m) | ❌ | ❌ | ✅ (BP3, 5m) |
| Task focus block (uncached, last) | ✅ | ✅ | node source text only | ✅ |

### Role memory: per-agent expertise files

Each role keeps a short markdown file of lessons about this project, written from its own perspective. It lets an agent carry expertise across tasks without carrying a long context.

```
.review/agents/
  manager.md
  qa.md
  developer.md
  style.md          # blind summary agent: format/style lessons only
  archive/          # lessons that left a file, never loaded into prompts
```

#### When an entry is written

Only on evidence:

- **Approved work** that taught something non-obvious (approval alone is not a lesson).
- **A wrong assumption**, detected by a failing test, a rejected dispute or a structure violation. This is the most valuable trigger.

#### Rules

1. **Memory respects blinding.** Each role reads only its own file. QA never sees the developer’s notes, because they describe the implementation. The blind summary agent gets no project memory, only `style.md` with format lessons: a note about what the code “really does” would bias exactly the comparison blinding protects.
2. **Memory never overrides the design.** A lesson that contradicts the ratified design or policy becomes a proposed design amendment for a human, not a memory entry. Otherwise the memory files become a second, unratified spec.
3. **Agents propose; the manager verifies.** An agent submits at most one or two candidate entries per task, each citing evidence (test id, trace id, clause id or commit). The manager accepts an entry only after checking the evidence in the trace, not the agent’s report. Files are committed, so humans see every change in PR diffs.
4. **Patterns, not incidents.** An entry states a reusable rule (“money values are `Decimal`; check before arithmetic”), not a story (“on 23 Dec I broke `fees.compute`”). Similar entries are merged rather than appended.
5. **Size cap and pruning.** Each file has a budget of about 1.5–2k tokens. Entries whose anchored nodes changed content hash are flagged for re-check; entries unused for N runs expire. Entries that expire, no longer fit or are replaced move to `archive/<role>.md` with the reason; they are never loaded into a prompt, and their ids are never reused.
6. **Versioned for caching.** The file sits in the role’s cached prefix, after the design doc. Accepted entries are applied in batches at run boundaries, never mid-run, so caches are not invalidated on every task.

#### Entry format

```markdown
### M-012 · Money is Decimal, never float
- **Pattern:** values from `billing/` and `ledger/` are `Decimal`; mixing with float raises at runtime.
- **Applies to:** billing.*, ledger.*
- **Source:** assumption_wrong · run r_0142 · test test_fee_rounding
- **Anchors:** billing.fees:compute@sha256:4be1…
- **Status:** active · used 6× · last used r_0150
```

#### Update flow

```mermaid
flowchart LR
    A["Task ends<br/>approved, or wrong<br/>assumption detected"] --> B["Agent proposes<br/>1–2 entries<br/>with evidence"]
    B --> C{"Manager checks<br/>evidence in trace"}
    C -- "no evidence" --> X["Rejected"]
    C -- "conflicts with<br/>design / policy" --> H["Proposed amendment<br/>→ human"]
    C -- "valid" --> D["Merge / dedupe<br/>enforce size cap"]
    D --> E["Applied at next<br/>run boundary<br/>(new file version)"]
    E --> F["Committed in<br/>.review/agents/"]
```

---

## 3. Database (SQLite, local, gitignored)

```mermaid
erDiagram
    RUNS ||--o{ REVIEW_STATE : produces
    RUNS ||--o{ METRICS : produces
    RUNS ||--o{ AGENT_RUNS : contains
    AGENT_RUNS ||--o{ TOOL_CALLS : logs
    AGENT_RUNS ||--o{ MEMORY_ENTRIES : proposes
    NODES ||--o{ NODES : "parent of"
    NODES ||--o{ EDGES : "src / dst"
    NODES ||--o{ SUMMARIES : has
    NODES ||--o| ACCEPTANCE : "accepted as"
    NODES ||--o{ REVIEW_STATE : "is in"
    NODES ||--o{ METRICS : measured
    NODES ||--o{ COVERAGE : "covered by"

    RUNS {
        text run_id PK
        text commit_sha
        text design_version
        text harness_version
        text started_at
        text status
    }
    NODES {
        text node_id PK
        text kind "module|class|function"
        text path
        text qualname
        text parent_id FK
        int start_line
        int end_line
        text content_hash
        text lang
    }
    EDGES {
        text src_id FK
        text dst_id FK
        text kind "calls|imports|inherits|dataflow"
        int weight
    }
    SUMMARIES {
        text node_id FK
        text content_hash
        text kind "is|ought"
        text text
        text model
        text prompt_version
    }
    ACCEPTANCE {
        text node_id PK
        text accepted_hash
        text reviewer
        text accepted_at
    }
    REVIEW_STATE {
        text run_id FK
        text node_id FK
        text state
        text reasons_json
    }
    METRICS {
        text run_id FK
        text node_id FK
        text metric
        real value
    }
    COVERAGE {
        text node_id FK
        text test_id
        text origin "acceptance|developer"
    }
    AGENT_RUNS {
        text agent_run_id PK
        text run_id FK
        text role
        text model
        text prefix_hash
        int input_tokens
        int cache_read_tokens
        real cost
    }
    TOOL_CALLS {
        text agent_run_id FK
        int seq
        text tool
        text args_json
        text result_ref
    }
    MEMORY_ENTRIES {
        text entry_id PK
        text role
        text agent_run_id FK
        text source "approved|assumption_wrong"
        text evidence_ref
        text anchors_json
        text status "proposed|active|flagged|expired|rejected"
        int uses
        text file_version
    }
```

The generic `METRICS` table is what makes charts extensible: a new software-engineering chart is new metric rows plus an overlay registry entry. No schema or frontend change.

**Why SQLite and not a graph database.** The data is a graph, but the graph *work* (cycles, blast radius, staleness, coupling) runs once per run in the engine, in memory with networkx, and is stored as rows. The frontend only does key lookups: nodes in a scope, edges between them, overlay values by node id. A graph database would add a server the local extension and the static demo site cannot run, for no gain at this scale. When traversal is needed in SQL, a recursive CTE covers it. Storage sits behind a small interface (`get_graph`, `get_overlay`, `affected_by`), so a graph-database backend for org-wide, cross-repo analysis remains a roadmap option.

**Role memory lives in files.** `.review/agents/<role>.md` is what the agent reads and the only source of truth: each entry carries its evidence, source run, anchors, status and use count, and git holds its history. The calls that proposed and reviewed it are in `AGENT_RUNS`. The `MEMORY_ENTRIES` table is reserved for a later audit view and is not written yet.

**Checkpoint tables are separate.** LangGraph’s checkpointer keeps its own tables (in `.review/cache/loop.db`) for resuming the loop. The tables above are the audit trail for the review surface. They are linked by storing the LangGraph `thread_id` on `RUNS`.

---

## 4. Charts: one base graph, many overlays

### 4.1 Base layer: review state (node colour is reserved for this)

```mermaid
flowchart TB
    subgraph billing["billing (module)"]
        charge["charge.run<br/>✓ accepted"]
        retry["retry.with_backoff<br/>! needs correction"]
        fees["fees.compute<br/>M edited"]
    end
    subgraph ledger["ledger (module)"]
        post["post_entry<br/>? unverified"]
        recon["reconcile<br/>A created"]
    end
    charge --> retry
    charge --> fees
    fees --> post
    recon --> post

    classDef accepted stroke:#8250df,stroke-width:2px
    classDef needs fill:#ffebe9,stroke:#d1242f,stroke-width:2px,color:#d1242f
    classDef edited fill:#fff8c5,stroke:#9a6700,color:#9a6700
    classDef unverified fill:#fff1e5,stroke:#bc4c00,color:#bc4c00
    classDef created fill:#dafbe1,stroke:#1a7f37,color:#1a7f37
    class charge accepted
    class retry needs
    class fees edited
    class post unverified
    class recon created
```

### 4.2 Same layout + complexity and cycles overlays

Same nodes, same positions. Complexity is shown in the label here (in the real UI it is node size), and the dependency cycle is a red highlighted edge pair.

```mermaid
flowchart TB
    subgraph billing["billing · max complexity 14"]
        charge["charge.run<br/>✓ · cc 6"]
        retry["retry.with_backoff<br/>! · cc 14 ⬤⬤⬤"]
        fees["fees.compute<br/>M · cc 4"]
    end
    subgraph ledger["ledger · max complexity 9"]
        post["post_entry<br/>? · cc 9 ⬤⬤"]
        recon["reconcile<br/>A · cc 3"]
    end
    charge --> retry
    charge --> fees
    fees --> post
    recon --> post
    post -. "cycle 1" .-> fees

    classDef accepted stroke:#8250df,stroke-width:2px
    classDef needs fill:#ffebe9,stroke:#d1242f,stroke-width:2px,color:#d1242f
    classDef edited fill:#fff8c5,stroke:#9a6700,color:#9a6700
    classDef unverified fill:#fff1e5,stroke:#bc4c00,color:#bc4c00
    classDef created fill:#dafbe1,stroke:#1a7f37,color:#1a7f37
    class charge accepted
    class retry needs
    class fees edited
    class post unverified
    class recon created
    linkStyle 2 stroke:#d1242f,stroke-width:3px
    linkStyle 4 stroke:#d1242f,stroke-width:3px
```

### 4.3 Overlay catalogue and channels

| Overlay | Principle | Channel | Roll-up |
|---|---|---|---|
| Review state | Core states | **Node colour (reserved)** | Highest precedence |
| Cyclomatic complexity | Simplicity | Node size | max |
| Coupling (fan-in/out, instability) | Low coupling | Border thickness | mean |
| Cohesion (LCOM) | High cohesion | Fill opacity | mean |
| Dependency cycles | Acyclic deps | Red edge highlight | — |
| Layer violations | Layered architecture | Dashed red edge | — |
| Churn × complexity | Hotspots | Halo | max |
| Coverage (acceptance vs developer) | Verifiability | Badge | min |
| Near-duplicates | DRY / reuse | Linking edge | — |

Rules: one channel per overlay, colour reserved for review state, at most two overlays on at once.

### 4.4 UI sketch

```
┌─ Review Surface ─────────────────────────────────────────────────────┐
│ Run r_0142 · commit 9f3c2e1 · design v7          [Analyse ▶]        │
├───────────────┬──────────────────────────────────────────────────────┤
│ OUTLINE       │  GRAPH  (scope: billing)                             │
│ ▾ billing   S │                                                      │
│   ✓ charge    │     [charge ✓]──▶[retry ! ⬤⬤⬤]                       │
│   ! retry     │         │                                            │
│   M fees      │         ▼                                            │
│ ▾ ledger    ? │     [fees M]◀━━━cycle━━━▶[post ? ⬤⬤]◀──[recon A]     │
│   ? post      │                                                      │
│   A reconcile │  Overlays: [✓] Complexity  [✓] Cycles  [ ] Coupling  │
│               │            [ ] Cohesion    [ ] Layers  [ ] Hotspots  │
├───────────────┴──────────────────────────────────────────────────────┤
│ retry.with_backoff · ! needs correction                              │
│ IS  (blind): retries 5× with fixed 2s delay, swallows final error    │
│ OUGHT (v7):  retries 3× with exponential backoff, re-raises on fail  │
│ Acceptance: 1/3 failing · Developer tests: 4/4 passing               │
│ [Compare] [Open trace] [Contest]                                     │
└──────────────────────────────────────────────────────────────────────┘
```

---

## 5. API

The response shape matches the file layout, so the same JSON serves the VS Code webview (`postMessage`), the static demo site (files) and any future server.

### 5.1 Endpoints

| Method | Path | Returns | Where |
|---|---|---|---|
| GET | `/runs/latest` | Run metadata | All |
| GET | `/tree?root=<id>&depth=1` | Containment children | All |
| GET | `/nodes/<id>` | Span, is/ought, state, coverage, traces | All |
| GET | `/graph?scope=<id>&depth=2&edges=calls,imports` | Nodes + edges | All |
| GET | `/overlays` | Overlay registry | All |
| GET | `/overlays/<name>?scope=<id>` | Values or edges | All |
| GET | `/runs/<id>/agents` | Agent runs + tool calls | All |
| POST | `/runs` | Start analysis | Local only |
| GET | `/runs/<id>/events` | Progress (SSE) | Local only |
| POST | `/nodes/<id>/accept` `{hash}` | Writes acceptance via engine | Local only |
| POST | `/nodes/<id>/contest` `{reason}` | Marks contested | Local only |

### 5.2 `GET /graph?scope=billing&depth=2&edges=calls`

```json
{
  "run_id": "r_0142",
  "scope": "billing",
  "nodes": [
    { "id": "billing", "kind": "module", "label": "billing", "parent": null,
      "state": "stale", "has_children": true },
    { "id": "billing.retry:with_backoff", "kind": "function", "label": "with_backoff",
      "parent": "billing.retry", "state": "needs_correction", "has_children": false }
  ],
  "edges": [
    { "src": "billing.charge:run", "dst": "billing.retry:with_backoff",
      "kind": "calls", "weight": 3 }
  ]
}
```

### 5.3 `GET /overlays`

```json
[
  { "name": "complexity", "label": "Cyclomatic complexity", "type": "number",
    "channel": "size", "levels": ["function", "class", "module"],
    "rollup": "max", "range": [1, 40] },
  { "name": "cycles", "label": "Dependency cycles", "type": "edges",
    "channel": "edge_highlight", "levels": ["module"] }
]
```

### 5.4 `GET /overlays/complexity?scope=billing`

```json
{
  "name": "complexity",
  "run_id": "r_0142",
  "values": {
    "billing.retry:with_backoff": 14,
    "billing.charge:run": 6,
    "billing": 14
  }
}
```

### 5.5 `GET /overlays/cycles?scope=root`

```json
{
  "name": "cycles",
  "run_id": "r_0142",
  "edges": [
    { "src": "billing", "dst": "ledger", "cycle_id": 1 },
    { "src": "ledger", "dst": "billing", "cycle_id": 1 }
  ]
}
```

### 5.6 `GET /nodes/billing.retry:with_backoff`

```json
{
  "id": "billing.retry:with_backoff",
  "path": "billing/retry.py",
  "span": [12, 41],
  "content_hash": "sha256:4be1…",
  "state": "needs_correction",
  "reasons": [
    { "kind": "diverges", "detail": "retry count and backoff differ from ought v7" },
    { "kind": "acceptance_failing", "test_id": "test_retry_reraises" }
  ],
  "is":    { "text": "Retries 5× with a fixed 2s delay; swallows the final error.",
             "model": "claude-haiku-5-5", "prompt_version": "is-v3" },
  "ought": { "text": "Retries 3× with exponential backoff; re-raises on final failure.",
             "design_version": "v7", "ratified_by": ["megha", "arvindh"] },
  "coverage": { "acceptance": { "passing": 2, "failing": 1 },
                "developer":  { "passing": 4, "failing": 0 } },
  "acceptance": null,
  "trace_ref": "/runs/r_0142/agents#ar_0031"
}
```

### 5.7 `GET /runs/r_0142/agents`

```json
[
  { "agent_run_id": "ar_0031", "role": "blind_summary", "model": "claude-haiku-5-5",
    "prefix_hash": "sha256:91c0…", "input_tokens": 1840, "cache_read_tokens": 1210,
    "cost": 0.0009,
    "tool_calls": [] },
  { "agent_run_id": "ar_0032", "role": "developer", "model": "claude-sonnet-5-6",
    "prefix_hash": "sha256:7d2a…", "input_tokens": 31200, "cache_read_tokens": 26400,
    "cost": 0.021,
    "tool_calls": [
      { "seq": 1, "tool": "read_file", "args": { "path": "billing/retry.py" } },
      { "seq": 2, "tool": "run_tests", "args": { "suite": "acceptance" } }
    ] }
]
```

### 5.8 Frontend flow

1. `GET /graph` → lay out once.
2. `GET /overlays` → build toggles and legends.
3. Toggle on → `GET /overlays/<name>` → map values onto the declared channel by node id. No re-layout.
4. If an overlay’s `run_id` ≠ the graph’s `run_id` → refetch, never paint stale data.

---

## 6. Static demo site layout

The same API, exported as files by CI and deployed to GitHub Pages:

```
site/
  index.html                         landing page
  viewer/                            static graph viewer (same as VS Code webview)
  data/
    runs/latest.json
    tree/<node_id>.json
    nodes/<node_id>.json
    graph/<scope>.json
    overlays/index.json
    overlays/<name>/<scope>.json
    runs/<run_id>/agents.json
```

Every page footer shows the commit SHA, run time and a link to the GitHub Actions run that generated it.

---

## 7. Source code layout

A monorepo with three languages, each where it belongs: **Python** for the engine and agents, **TypeScript** for the VS Code extension (required by VS Code), and **JavaScript** for the shared graph viewer.

```
review-surface/
├── engine/                      # Python package "revsurf" — all logic lives here
│   ├── pyproject.toml
│   ├── src/revsurf/
│   │   ├── cli.py               # thin CLI: analyse, export, accept, check, serve
│   │   ├── config.py            # paths, model per role, TTLs, budgets
│   │   ├── model/               # pydantic types: Node, Edge, Summary, ReviewState, Run
│   │   ├── parse/
│   │   │   ├── walker.py        # stdlib `ast` walk → nodes + spans
│   │   │   ├── hashing.py       # normalised content hashes
│   │   │   └── identity.py      # stable node ids, rename/move tracking
│   │   ├── graph/
│   │   │   ├── build.py         # networkx graph: contains/calls/imports
│   │   │   ├── metrics/         # complexity, coupling, cohesion, cycles, layers, hotspots
│   │   │   └── overlays.py      # overlay registry (name, channel, rollup)
│   │   ├── state/
│   │   │   ├── review_state.py  # computes states + precedence
│   │   │   └── staleness.py     # stale-by-dependency
│   │   ├── store/
│   │   │   ├── db.py            # SQLite schema + queries (rebuildable cache)
│   │   │   └── repo_files.py    # read/write .review/ (ought, acceptance, structure)
│   │   ├── checks/
│   │   │   ├── tests.py         # pytest + coverage, tags acceptance vs developer
│   │   │   ├── structure.py     # tree diff against structure map
│   │   │   └── reuse.py         # near-duplicate detection vs utility index
│   │   ├── agents/
│   │   │   ├── llm.py           # Anthropic client: caching, retries, rate limits
│   │   │   ├── tracing.py       # writes agent_runs / tool_calls
│   │   │   ├── prompts/
│   │   │   │   ├── builder.py   # per-role allowlists → cached prefixes
│   │   │   │   └── templates/   # role prompts as .md files
│   │   │   ├── roles/           # blind_summary.py, qa.py, developer.py, manager.py
│   │   │   ├── guards.py        # path/capability hook for the developer agent
│   │   │   ├── memory.py        # role memory: propose, verify, merge, prune, render
│   │   │   └── loop.py          # LangGraph StateGraph + SQLite checkpointer
│   │   └── export/
│   │       ├── shapes.py        # API response shapes (one source of truth)
│   │       ├── static.py        # writes site/data/*.json
│   │       └── server.py        # optional local FastAPI for the same shapes
│   └── tests/
├── extension/                   # TypeScript VS Code extension (thin)
│   ├── package.json             # commands, views, contributes.colors
│   └── src/  extension.ts · engine.ts (spawn CLI) · tree.ts · decorations.ts · graphPanel.ts
├── viewer/                      # static graph page (Cytoscape + ELK), used by both
├── site/                        # landing page; CI copies viewer + data in
├── demos/                       # small Python projects with seeded drift bugs
├── docs/                        # The Review Surface + this architecture doc
└── .github/workflows/
    ├── ci.yml                   # lint, test engine + extension
    └── review.yml               # run engine on demos/demo-repo, deploy Pages
```

### Rules that keep the codebase honest

- **The engine is a library; the CLI is a thin wrapper.** The extension, CI and site contain no logic. They call the CLI or read its JSON.
- **Blinding is enforced by types.** `prompts/builder.py` takes typed inputs per role. The blind-summary builder has no parameter that accepts design text, so passing it is impossible rather than discouraged.
- **One file defines the API shapes.** `export/shapes.py` holds the pydantic models used by the static export, the local server and the extension, so they cannot drift apart.
- **The project enforces its own layering** with `import-linter`: `parse` may not import `agents`, `agents/roles` may not import `store`, and so on. The structure-map idea, applied to this codebase.

### Key sketches

Prompt builder (where blinding happens):

```python
def blind_summary_prompt(node_source: str, policy: Policy) -> Prompt:
    return Prompt(system=[policy.block(cache="1h")],
                  task=render("blind_summary", source=node_source))

def qa_prompt(design: DesignDoc, policy: Policy, node_id: str) -> Prompt:
    return Prompt(system=[policy.block(cache="1h"), design.block(cache="1h")],
                  task=render("qa", task=task))
```

Orchestration loop (deterministic routing only):

```python
g = StateGraph(LoopState)
g.add_node("qa", run_qa)
g.add_node("develop", run_developer)
g.add_node("verify", manager_verify)
g.add_node("human_gate", await_human)          # interrupt() for ratification
g.add_edge(START, "qa")
g.add_edge("qa", "develop")
g.add_conditional_edges("develop", route_after_develop)  # checks fail: retry, up to 3 tries
g.add_conditional_edges("verify", route_after_verify)  # pass / retry if tries left / human
loop = g.compile(checkpointer=SqliteSaver.from_conn_string(".review/cache/loop.db"))
```

### Dependencies

| Area | Packages |
|---|---|
| CLI and types | `typer`, `pydantic` |
| Parsing and graph | stdlib `ast`, `networkx`, `radon` (complexity) |
| Models and agents | `anthropic`, `claude-agent-sdk` |
| Orchestration | `langgraph`, `langgraph-checkpoint-sqlite` |
| Checks | `pytest`, `coverage`, `import-linter` |
| Optional local API | `fastapi` |
| Extension and viewer | `@types/vscode`, `cytoscape`, `cytoscape-elk` |

Python 3.11+. The parser sits behind a `Parser` interface, so tree-sitter can add other languages later without touching the rest of the engine.

### Build order for the hackathon week

1. `parse` → `graph` → `store` → `export/static`: a working graph on the site, no AI yet.
2. `blind_summary` + `review_state`: the divergence flag.
3. `checks` + `loop` with QA → developer → verify: the agent traces.
4. `review.yml` deploying to GitHub Pages, plus a minimal extension (tree view + Analyse button).
5. Role memory: one wrong assumption becoming an entry, and that entry preventing the same mistake on the next task.
6. Overlays, the landing page polish and the walkthrough video.
