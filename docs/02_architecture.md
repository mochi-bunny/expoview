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
| Developer agent | An **agent backend** (`agents/backends.py`) with no runtime built-in tools: the Claude Agent SDK for the `anthropic` and `claude-code` providers, or the user's `opencode` CLI for `opencode`. It gets six in-process tools (list, read, edit, write, run its own developer tests, propose a QA test) that check the structure map's writable paths and write the trace; the opencode backend reaches them over MCP, and every call runs in this process. It works on a temporary copy; a person applies the resulting patch | It needs to edit files and run tests. Capabilities, not instructions, keep it in bounds: the tools exist only in the engine, behind the PathGuard. Acceptance tests are read-only to it. |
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
    loop until both kinds of test pass (up to 3 tries)
        D->>T: Run developer tests only
        T-->>D: Results
        D-->>M: Change + developer tests
        opt Developer proposed QA tests
            M->>T: Run each proposed test
            M->>M: Judge against design, approve or reject
            M-->>Q: Approved tests join the acceptance tests
        end
        Q->>T: Run acceptance tests only (by the engine, no model call)
        T-->>D: Failures, if any
    end
    M->>T: Fresh run of both kinds of test
    M->>M: Structure diff + near-duplicate check
    alt passes
        M->>H: Conclude the loop, hand to review surface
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

### Product design workflow (before the loop)

`revsurf design` is separate from the delegation loop. It turns a user's idea into an approved SRS, which the manager splits into loop tasks. No step in it changes code.

```mermaid
sequenceDiagram
    actor U as User
    participant D as Designer
    participant R as Researcher
    participant E as Engine
    participant M as Manager
    U->>D: Idea
    loop Until the feature list is agreed
        D->>R: Features to check
        R->>R: Read the code (read-only tools)
        R->>E: Exists? What breaks? What changes?
        E->>D: Findings, with item ids checked (research/F1.md)
        D->>U: Fit with policy, questions, recommendation
        U->>D: Agree, change or drop
    end
    U->>D: /draft
    D->>U: design.md + srs.md
    U->>E: /approve
    E->>E: Check the SRS, save its behaviour to .review/ought/
    E->>M: Approved SRS
    M->>U: plan.md: ordered loop tasks
```

| | Designer | Researcher | Manager (planning) |
|---|---|---|---|
| Policy and structure map | ✅ | ✅ | ✅ |
| Existing approved designs | ✅ | ✅ | ❌ gets the approved SRS |
| Project outline (names, no code) | ✅ | ✅ | ✅ |
| Source code | ❌ **never** | ✅ read-only | ❌ |
| Conversation with the user | ✅ | ❌ | ❌ |
| Tools | none | `search_code`, `read_file`, `find_links` | none |

Rules enforced by code, not by a prompt:

- A feature marked `conflicts` cannot be drafted or approved.
- If the agreed features change after a draft, the SRS must be drafted again.
- The SRS needs numbered requirements, every agreed feature, and behaviour text for each item in an allowed area.
- Only the user's approval writes to `.review/ought/`. The text saved is exactly what the user read.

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
    NODES ||--o| SCHEMA_TABLES : "defines table"
    SCHEMA_TABLES ||--o{ SCHEMA_RELATIONS : "from / to"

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
        text file_hash "whole file, for line ranges"
        text lang
    }
    EDGES {
        text src_id FK
        text dst_id FK
        text kind "calls|imports|inherits|dataflow|reads|writes"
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
    SCHEMA_TABLES {
        text node_id FK
        text table_name
        text columns_json
    }
    SCHEMA_RELATIONS {
        text from_table
        text to_table
        text from_card
        text to_card
        text via_column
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

**Planned for the database view and navigation (4.5, 4.6):** `SCHEMA_TABLES`, `SCHEMA_RELATIONS`, `NODES.file_hash` and the `reads` and `writes` edge kinds, which link functions to model classes. The schema tables are recomputed each run.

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
│ [Compare] [Open trace] [Contest] [Go to code] [Peek code]            │
└──────────────────────────────────────────────────────────────────────┘
```

### 4.4a Layers (built)

Every file gets a layer: Front end, API, Logic, Data, Background jobs or Operations. People name
folders as they like, so the guess rests on what the code does:

1. An entry in the layer map (`layers:` in `.review/structure.yaml`, below) always wins.
2. Evidence in the code: the file type (`.html`, `.sql`, `.sh`) and what it uses, such as a web
   server, SQL, the browser's page, a scheduler or an email library. Library names count only when
   imported. This alone decides most files.
3. Words in the file's own code, such as `request` or `job`. Imports and names from other files,
   such as `repository.insert_order` or `ApiError`, are left out, and so are web words in a file
   that calls someone else's API. There are no Data words: only real database use counts.
4. Folder and file names add a little.
5. The rest are placed by their links, one file at a time, starting with the one whose neighbours
   are best known. Used only by one layer: that layer (except Data). Used by the API and using
   Data: Logic. Only decisions made on good evidence are passed on.
6. Anything still unclear is Logic.

Tested with every folder and most files of `demo-repo-four` renamed to meaningless names: all 23
files land where they do with the real names. Classes and functions take their file's layer;
folders get none. Each file records why, and the viewer shows it.

**The layer map (built).** The guesses are saved, so a layer never changes without a person seeing it.

1. `analyse` writes them under `layers:` in `.review/structure.yaml` as **proposed** entries, each with
   a clause id (`L-01`…), a confidence (high: clear evidence in the code; medium: placed by links or
   several small signs; low: no sign, so Logic) and the evidence. A folder gets one entry when all its
   files share a layer; otherwise it is split into subfolders and files. A folder that holds an
   approved entry is always split, so a proposal never claims a part a person placed.
2. Only the `layers:` block is rewritten. The rest of the file and its comments stay, and nothing is
   written when nothing changed.
3. A person approves entries with `revsurf layers --approve <path>` or `--approve-all`, or with
   **Approve** in the graph (`POST /layers/approve` in `serve`, the same command in VS Code). The entry
   becomes `status: "ratified"` with `approved_by` set to their git name. A plain `path: Layer` line
   written by hand counts as approved.
4. Approved entries are never changed by the tool; only a person edits them. Proposed ones are
   refreshed from the code on every `analyse`, keeping their clause ids, and new folders are proposed.
   Files no entry covers, such as one added since the last analysis, are listed as unmapped.
5. When results are exported or checked, each file takes the layer of the longest entry that covers
   it, and is marked approved, proposed or unmapped. Proposed layers are explained with the tool's
   own evidence.

**Layer rules (built).** Calls and imports between layers are checked against rules, by default:
pages must not use Data directly (`L-RULE-01`); Data must not call pages or the API (`L-RULE-02`);
business code must not depend on pages or the API (`L-RULE-03`). `layer_rules:` in `structure.yaml`
replaces them; `layer_rules: []` turns them off. A break between two **approved** layers is a
structure finding with its clause id, in `analyse`, after a review, and in the manager's checks in
the agent loop. A break that rests on a proposed layer is only shown, so a guess never makes
something need correction. No AI is involved in any of this.

- **Whole project, Layers:** one lane per layer, in that order, with a card per file. Calls between
  functions are drawn between their files. It is the default when a project has more than one layer.
- **One layer:** only that layer's files, grouped by folder, with "Used by" and "Uses" columns for
  files in other layers, each labelled with its layer.
- **Folders** groups the whole project by folder, as before.

The export adds `layer` to every graph node and writes `layers.json`: each layer, its files with the
reason, confidence and map status, how many calls and imports cross from one layer to another, the
map's entries, the unmapped files and the rule breaks. Each layer's page in the viewer lists its map
entries with **Approve** buttons and its rule breaks. The outline lists layers and files as trees
that open and close.

### 4.5 Database view: schema relations

**Status: planned.** This panel sits under the swimlane flow. The swimlane view itself (views such as Back-end, sections such as Databases, lanes and `flow_id`) is not specified in this document yet and has to be defined first.

When the Databases section is chosen (Back-end → Databases, or drilling into the Data lane from the whole-project view), show an entity-relationship panel under the swimlane flow.

- **Source:** the engine reads ORM model classes (SQLAlchemy, Django) from the AST: table name, columns, primary keys, `ForeignKey` and `relationship()`. If the repo uses SQL migrations instead, parse the `CREATE TABLE` / `REFERENCES` statements. No database connection is needed.
- **Entities:** one box per table, with the table name in the header and its key columns (PK, FK, and the columns the current flow reads or writes) as rows. Cap the visible columns at about 6 and list the rest in the detail panel.
- **Relations:** lines between tables with cardinality (1, \*), drawn from foreign keys.
- **Link to the flow:** tables the current flow touches are emphasised and badged `read` or `write`, from the `reads` and `writes` edges of the flow’s functions. Tables it doesn’t touch are dimmed but stay visible.
- **Review state:** each table header takes the review-state colour of its model class node. A model that drifted from its ratified design shows red here too.
- **Overlays:** not drawn in this panel, because dimming and the `read`/`write` badge would clash with the opacity and badge channels in 4.3.
- **Click:** a table opens its detail panel, and Go to code (4.6) opens its model file at the class’s line range, like any other node.
- **Layout:** stable positions computed once per schema version, so switching flows only changes the emphasis.

```mermaid
erDiagram
    customers ||--o{ orders : "orders.customer_id"
    orders ||--o{ payments : "payments.order_id"
    customers {
        int id PK
    }
    orders {
        int id PK
        int customer_id FK
        numeric total
    }
    payments {
        int id PK
        int order_id FK
    }
```

**Acceptance check:** choosing Databases on `demo-repo/` shows the checkout tables with their foreign-key relations, `orders` and `payments` badged `write`, and the `payments` model in red if its seeded drift bug is present. `demo-repo/` has no database models yet, so this needs `db/models.py` with those tables, a checkout flow that writes to them, and the seeded bug.

### 4.6 Navigate to source from any chart element

**Status: planned.** Every function, module, table, step and error in the charts can take the user to the real code. The review surface never edits source; navigation opens the normal editor (or GitHub on the demo site), where the code can be viewed in full.

**Interactions**

- Single click: select the element and show its detail panel.
- Double-click, or Enter on a focused element: go to code.
- Right-click, Shift+F10 or the context-menu key: open a menu with
  - **Go to code**: open the file at the element’s line range.
  - **Peek code**: show the range inline under the chart, read-only, without leaving the view.
  - **Copy node id**.
- The detail panel also has Go to code and Peek code buttons, so every action works by keyboard.

**What “the code” means for each element**

| Element | Opens |
|---|---|
| Function or class step | Its definition’s line range |
| Module | The top of the file |
| Table (schema panel) | The model class that defines it |
| Error (failing test, structure violation) | The error’s own `location` (5.6), e.g. the failing test |
| Lane or section header | Reveals the section’s folder in the Explorer |

**VS Code**

- The webview sends `{ type: "openSource", nodeId }` to the extension. The extension resolves the id to a path and range from the engine’s current index, never from the webview’s copy, so it is never stale.
- It opens the file with `showTextDocument` (preview tab), selects the range, scrolls it to the centre and highlights it briefly with a decoration.
- If the file’s `file_hash` differs from the analysed run, it shows “Code has changed since the last analysis; lines may have moved” and offers to re-run. This compares the whole file, not the node’s `content_hash`, because an edit above a function moves its lines without changing the function.

**Demo site**

- Go to code opens GitHub at the analysed commit, e.g. `…/blob/<commit_sha>/<path>#L11-L26`, in a new tab. Pinning to the commit keeps the line numbers correct. The link works only for people who can open the repository.
- Peek code reads the snippet from the export, so it works without GitHub. Exported snippets are public wherever the site is.

**Acceptance checks**

- Right-clicking `billing.charge:run_charge` and choosing Go to code opens `billing/charge.py` with lines 11–26 selected.
- Peek code on the `payments` table shows the `Payment` model class.
- After editing the file without re-running, Go to code shows the staleness warning.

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
| GET | `/schema?view=backend&section=databases&flow=<flow_id>` | Tables + relations for the database view (planned) | All |
| GET | `/source/<node_id>` | Source snippet, line range and GitHub link (planned) | All |
| POST | `/runs` | Start analysis | Local only |
| GET | `/runs/<id>/events` | Progress (SSE) | Local only |
| POST | `/nodes/<id>/accept` `{hash}` | Writes acceptance via engine | Local only |
| POST | `/nodes/<id>/contest` `{reason}` | Marks contested | Local only |
| POST | `/layers/approve` `{path}` | Approves a layer map entry, or every proposal with `"*"` | Local only |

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
    { "kind": "acceptance_failing", "test_id": "test_retry_reraises",
      "location": { "path": "tests/acceptance/test_billing_acceptance.py", "lines": [16, 27] } }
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

### 5.8 `GET /schema?view=backend&section=databases&flow=<flow_id>`

Planned, for the database view (4.5). `access` is `read`, `write` or `null` if the flow doesn’t touch the table.

```json
{
  "run_id": "r_0142",
  "tables": [
    { "id": "orders", "node_id": "db.models:Order", "state": "edited",
      "access": "write",
      "columns": [
        { "name": "id", "key": "PK" },
        { "name": "customer_id", "key": "FK" },
        { "name": "total", "key": null }
      ],
      "location": { "path": "db/models.py", "lines": [14, 32] } }
  ],
  "relations": [
    { "from": "customers", "to": "orders", "from_card": "1", "to_card": "*",
      "via": "orders.customer_id" }
  ]
}
```

### 5.9 `GET /source/billing.charge:run_charge`

Planned, for navigation (4.6). `url` is `null` when the run has no commit or the repository has no GitHub remote.

```json
{
  "node_id": "billing.charge:run_charge",
  "path": "billing/charge.py",
  "lines": [11, 26],
  "content_hash": "sha256:4be1…",
  "file_hash": "sha256:c07a…",
  "language": "python",
  "text": "def run_charge(…):\n    …",
  "url": "https://github.com/<org>/<repo>/blob/9f3c2e1/<path>#L11-L26"
}
```

The static export writes `data/source/<node_id>.json` only for nodes that appear in a chart, with a size cap per snippet.

### 5.10 Frontend flow

1. `GET /graph` → lay out once.
2. `GET /overlays` → build toggles and legends.
3. Toggle on → `GET /overlays/<name>` → map values onto the declared channel by node id. No re-layout.
4. If an overlay’s `run_id` ≠ the graph’s `run_id` → refetch, never paint stale data.
5. Databases section chosen → `GET /schema` → lay out once per schema version. Switching flow only changes emphasis and badges.
6. Peek code → `GET /source/<node_id>`. Go to code → `openSource` message in VS Code, or `url` on the demo site.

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
    layers.json                              each layer, its files and why, links between layers
    schema/<view>/<section>/<flow_id>.json   planned (4.5)
    source/<node_id>.json                    planned (4.6), only nodes shown in a chart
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
│   │   │   ├── identity.py      # stable node ids, rename/move tracking
│   │   │   └── schema.py        # planned: tables + relations from ORM models or SQL migrations
│   │   ├── graph/
│   │   │   ├── build.py         # networkx graph: contains/calls/imports
│   │   │   ├── metrics/         # complexity, coupling, cohesion, cycles, layers, hotspots
│   │   │   ├── layers.py        # each file's layer from its code and links; proposal grouping
│   │   │   └── overlays.py      # overlay registry (name, channel, rollup)
│   │   ├── state/
│   │   │   ├── review_state.py  # computes states + precedence
│   │   │   └── staleness.py     # stale-by-dependency
│   │   ├── store/
│   │   │   ├── db.py            # SQLite schema + queries (rebuildable cache)
│   │   │   └── repo_files.py    # read/write .review/ (ought, acceptance, structure)
│   │   ├── checks/
│   │   │   ├── tests.py         # pytest + coverage, tags acceptance vs developer
│   │   │   ├── structure.py     # tree diff against structure map, plus layer rules
│   │   │   ├── layer_map.py     # layer map: save proposals, approve, unmapped files, rule breaks
│   │   │   └── reuse.py         # near-duplicate detection vs utility index
│   │   ├── agents/
│   │   │   ├── llm.py           # Anthropic client: caching, retries, rate limits
│   │   │   ├── tracing.py       # writes agent_runs / tool_calls
│   │   │   ├── prompts/
│   │   │   │   ├── builder.py   # per-role allowlists → cached prefixes
│   │   │   │   └── templates/   # role prompts as .md files
│   │   │   ├── roles/           # blind_summary.py, design.py, qa.py, developer.py, manager.py
│   │   │   ├── design.py        # product design workflow: designer, researcher, SRS, plan
│   │   │   ├── research_tools.py # read-only code search for the researcher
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
g.add_node("review_tests", run_test_review)
g.add_node("run_qa", run_acceptance_tests)
g.add_node("verify", manager_verify)
g.add_node("human_gate", await_human)          # interrupt() for ratification
g.add_edge(START, "qa")
g.add_edge("qa", "develop")
g.add_conditional_edges("develop", route_after_develop)  # own tests fail: retry, up to 3 tries
g.add_edge("review_tests", "run_qa")  # only if the developer proposed QA tests
g.add_conditional_edges("run_qa", route_after_run_qa)  # QA's tests fail: retry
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

After that: go to code and peek code (4.6), which need nothing else first, then the database view (4.5), once the swimlane view is specified.
