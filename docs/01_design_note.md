Design note · Dec 2026

# The Review Surface

Human review is now the bottleneck in AI-assisted development. These are the notes on what to build so that review cost scales with changed intent rather than with generated lines, and on which parts of that are still unsolved.

**Pop out** any section, or hover a callout, table or card, to open it in a floating panel. Drag it by its title bar, resize it from the corner, and pin it to the screen so it stays put while you read the rest.

## 00 The problem, stated precisely

Generation got cheap; verification did not.

The tempting fix is to make code easier to read: a language closer to English, so reviewers can skim it at the speed it arrives. Every attempt at this has failed in the same two ways, and both are worth stating because they rule out a large family of ideas.

- **Readable is not verifiable.** English is ambiguous about scope, reference and quantification. A reviewer reading English-shaped code feels comprehension without having it, which is worse than struggling with dense syntax and knowing to look harder. AppleScript is the standard example.
- **Verbosity costs review bandwidth.** Review time scales with tokens scanned, not with per-token difficulty. COBOL takes four to six times the lines of equivalent Python. If the machine writes ten times the code, making each unit five times longer makes the problem worse.

The time in a real review does not go to parsing syntax. It goes to blast radius, edge cases, invariants and consistency with the three other places that do the same thing. None of those get easier with friendlier syntax, and some get harder, because prose-like code invites skimming.

Reframe

Move the human's attention from the implementation to the specification, and let machines check that the implementation matches. The human layer gets smaller and more precise, not larger and more conversational.

## 01 The artifact model

Three things attached to every unit of code. They are not peers.

#### Is

An AI summary of what the code actually does. Regenerated on every change, never trusted on its own.

generated · blind

#### Ought

The ratified design statement: what this is supposed to do. The only layer a human authors and the only one a human must approve.

authored · ratified

#### Checked

Eval conditions. Tests, properties, type contracts, invariants. The only layer that executes and therefore the only one that cannot hold an opinion.

executable · arbiter

An AI summary you never believe on its own is safe to use, because its job is not to be an authority but to be one side of a comparison. “The model says this does X” is unfalsifiable. “The model reading only the code says X, the design says Y, and Y ≠ X” is a finding.

### The states this lets you distinguish

| Code says | Design says | Evals | Reading |
| --- | --- | --- | --- |
| X | X | pass | Aligned. Collapse it and move on. |
| X | Y | pass | The evals encode the wrong intent. This is the case that justifies the whole apparatus. |
| X | Y | fail | Ordinary bug. Already catchable, cheap. |
| X | X | fail | Implementation and intent agree. The eval is wrong or stale. |
| X | none | any | Undesigned code. Nothing says this should exist. Where generated drift accumulates. |
| X | Y | none | Unverified. Nothing would notice if it broke. An agreed-upon guess. |

Row two is the one nothing in a normal toolchain catches. Code that is plausible, self-consistent and tested, but drifted from intent, is precisely what a model produces, because the tests were generated alongside the code and inherited its misunderstanding. No existing tool compares either artifact against stated intent.

Give `unverified` the same visual weight as `diverges`. Eval coverage per node is computable from coverage data mapped onto AST ranges.

Tests in the checked layer carry their origin. **Acceptance tests**, written by QA from the design alone, are evidence that the code does what was intended. **Developer tests**, written with the code in view, are evidence that it does what the developer meant, which can share the code’s misunderstanding. Both count toward coverage, but a node covered only by developer tests is closer to `unverified` than it looks, and the interface should show which kind covers it.

## 02 Blinding

The discipline that makes every comparison above mean something.

If the model writing “what this is” can see the design statement, it will describe what the code *should* do. It pattern-matches to the stated intent and smooths over the divergence, destroying the exact signal the comparison exists to produce. This is easy to get wrong because the design text is sitting right there in context and feels helpful to include.

The same rule applies in three places:

- **Summaries** are generated from code alone, with the design hidden.
- **Acceptance tests** are generated from the design alone, with the implementation hidden. Tests written after seeing the code inherit the code's misunderstanding, which is why generated tests pass against generated bugs.
- **Compliance checks** read the tool-call trace, not the agent's report of what it did.

Rule

Blinding has to be enforced at the tool layer, not requested in a prompt. An agent that is told not to look at the implementation can still look at it. An agent without read access cannot.

## 03 The interface

Semantic zoom over derived views, with collapse as a verification claim.

Nested modules and functions that expand and contract, each node showing code, a derived diagram, or a summary. The UI itself is solved and has been built repeatedly. What makes this version different from the ones that died is not the visuals.

**Collapsing carries meaning.** A collapsed node means “I have read this and I accept its contract.” That turns review into a tree walk with memoization: review a module once, then review only its contract at every call site. Review cost stops scaling with total code and starts scaling with changed code.

**Acceptance is keyed to a content hash.** When code changes, that node and only that node goes unreviewed; its callers go stale-by-dependency. You get a precise mechanical answer to “what do I need to look at again.”

**Collapse exposes bad boundaries.** If collapsing a function makes its caller unreviewable, the contract is leaky. That is a defect in the code, not in the interface, and the tool makes it immediate rather than arguable.

### Constraints the dead attempts teach

- **Layout must be stable.** The moment expanding one node reflows the canvas, spatial memory dies, and spatial memory is the entire value. Code Bubbles solved this with rigid columns and gave up the free-form canvas to do it. Start with an outline, not a canvas.
- **Every level above the code must be generated, not authored.** Real semantic zoom means the parent view is not the concatenation of its children, so each level is its own artifact. Five hand-maintained levels means four that can drift. This is the maintenance cost that killed literate programming, whose named-chunk expansion was almost exactly this design.
- **View availability is level-dependent.** A dataflow diagram of a five-line function is noise. Of a package it is the point.
- **Code stays the source of truth.** Projectional editors (MPS) give you multiple projections of one AST, which is the right substrate, and lose git, grep and diff, which is why nobody adopts them.

## 04 Ratified summaries

Peer approval turns a description into a specification.

A reviewer-edited, peer-approved summary is a different object from a generated one. It states what the thing is supposed to do and two people have put their name on it. Which means divergence between code and summary becomes a detectable bug rather than a documentation smell.

The ratified summary *is* the design entry. Do not maintain a separate design document with a traceability matrix; that is how aerospace does it and it costs a meaningful fraction of total project effort. One artifact living at the node it governs cannot silently stop matching the way a document elsewhere does. Cross-cutting decisions that have no node (why Postgres, what was rejected) want ADR-style documents linked from the nodes they constrain.

### Where approval pays for itself

Approval requires two humans where review required one, so applied uniformly it makes the original problem worse. It only works because a summary is approved once and reused across many later reviews. Cost is per summary, not per review.

Reserve it for nodes that earn it, which you can compute without asking anyone:

- **High fan-in**, from the call graph.
- **Low churn**, from git history.
- **Frequently traversed during review**, from the tool's own telemetry.

In a typical codebase that is twenty to forty nodes, not thousands: the domain model, the auth boundary, the retry layer. Exactly the places a reviewer currently re-derives the same understanding over and over.

### Three states, not two

**Contested** matters as much as approved. Two reviewers failing to agree on a summary is a finding, not a workflow problem. It almost always means the code does two things or the boundary is in the wrong place. Forcing a resolution discards the most valuable signal the mechanism produces.

Separate *re-affirm* (code changed, summary still holds, one click, one person) from *re-ratify* (the summary itself changed, full approval). Invalidation is cheap and approval is expensive; if both cost the same, the backlog grows, people rubber-stamp, and the approvals stop meaning anything.

Risk

Ratification raises the cost of being wrong. People will read the approved summary instead of opening the node, which is the point, and also why an error inside one propagates further than an unreviewed comment ever would.

## 05 Reuse of existing utilities

An index beats retrieval here, and enforcement beats both.

A typical utility layer is 50 to 300 functions: signature plus a one-line summary each, roughly 5 to 25k tokens. That usually fits in context. Retrieval is for corpora that do not fit, and it is lossy by design. A miss produces a duplicate implementation, which is permanent drift: two retry helpers, both maintained, diverging, and now the next agent has two things to fail to find.

A static manifest in a cached system prompt has total recall and is deterministic. It beats RAG until the manifest stops fitting the budget.

If the corpus does outgrow that, the thing that makes code search fail is embedding the body. Index instead:

- the one-line **summary**, as a dense vector. Natural language to natural language matches far better than natural language to code.
- the **identifier and signature**, as BM25. Exact symbol matching is where pure semantic search collapses.
- **call sites**. How a function is used describes its intent better than its definition, and the call graph is already built.

### Two different causes, one solvable by search

1. **Did not know it existed.** An index fixes this.
2. **Found it, could not tell if it fit.** The signature was ambiguous about edge cases, so writing a fresh one felt safer. No amount of better search fixes this. It is the contract problem again.

And search only makes reuse available. Enforcement is a gate: after the change, check new functions against the index for near-duplicates and flag them. Post-hoc and mandatory catches strictly more than pre-hoc and voluntary, because it does not depend on the agent having thought to search.

## 06 Agent topology

The weakest part of the design, and the part to build last.

A designer / manager / QA / developer hierarchy is a human org chart. Human role separation exists to solve human constraints: limited working memory, low communication bandwidth, specialists who take years to train. Copying the structure imports solutions to problems models do not have, at the cost of a call multiplier and a lot of nondeterminism.

The test for each role: **name the failure a single agent with the same gates provably makes.**

Earns it

**QA blind to the implementation.** Writes acceptance tests from the design only. A single agent cannot un-know its own code, so this is a failure it structurally cannot avoid.

Earns it

**Designer separate from developer.** On privilege grounds, not cognitive ones. It must be structurally unable to write code. It works with the user before the loop starts, and learns about the code only through a read-only researcher. Its output is a design document and an SRS that the user approves.

Earns it

**Manager holding policy.** Context partitioning. Policy is background constraint and is the first thing dropped from a long context, so a specialist holding it fully and answering queries is a real win.

Does not

**An orchestrator that routes.** Orchestration is control flow. A model there adds nondeterminism exactly where you want predictability, and when the pipeline misbehaves you cannot tell whether the developer failed or the routing did.

Does not

**“Developer” as a distinct role.** That is just the agent.

### If there is a manager

- **Call it the manager, not the orchestrator.** A role named for routing accretes routing duties, and then a model is back in charge of the loop.
- **Read the trace, not the testimony.** An agent's self-report is the least reliable account of its own behaviour. The tool-call log is evidence; a report is an assertion. Let the agent report *why* and read the trace for *what*.
- **Policy means capabilities, not instructions.** Which tools, which paths, read or write, step and token budget. “Be strict” is unenforceable.
- **The manager should shrink over time.** Mechanically checkable policies belong in lint rules and CI, where they are free and cannot be wrong. Every violation caught by judgment should prompt “can this become a rule?” A policy enforced by a model is a policy not yet finished being specified.
- **Require a clause citation on every verdict.** “This violates policy” is unfalsifiable. “This violates P-7, which says X” is checkable in five seconds, and makes a wrong verdict visible rather than authoritative. It also surfaces conflicting clauses, which is a finding about the policy.
- **Give agents their unknowns, not just their slice.** An agent holding a subset of policy believes it holds all of it and violates things it never saw. Ship the shape of what is missing so it knows when to ask.

### The delegation loop

When the manager hands out a piece of work, tests come first and from QA, not from the developer who will write the code.

1. The manager sends the ratified design for the task to QA. QA writes acceptance tests from the design alone, with no access to the implementation or to the developer’s tests.
2. The manager gives the developer the design, the acceptance tests, the structure map and the utility index. The acceptance tests are read-only to the developer, enforced as a capability rather than requested.
3. The developer changes the code and writes its own tests for internals, edge cases and regressions. These are tagged as developer tests, and they are the only tests the developer runs. It may propose extra acceptance tests.
4. Once the developer's tests pass, the manager runs each proposed acceptance test and judges it against the design. Only approved tests join QA's; the rest are returned with the reason.
5. QA's acceptance tests run. QA never sees or runs the developer's tests. A failure goes back to the developer.
6. The manager takes neither result on trust. It gets fresh results for both kinds of test and runs the structure and reuse checks. When both pass and the feature performs as intended, the manager concludes the loop on that feature. Otherwise the work goes back with the failing test or the clause it breaks.

#### When the developer disputes a test

A developer who believes an acceptance test is wrong does not edit, skip or weaken it, and does not go to QA directly. Changes to acceptance tests travel through the manager:

1. The developer presents a modification request to the manager: which test, what it should assert instead, and the design statement it believes the test misreads.
2. The manager judges each request against the design. Invalid requests are returned with the reason, and the test stands.
3. For valid requests, the manager has QA revise the test. The request is passed on in terms of the design only, with the developer’s reasoning about the implementation stripped out, so QA stays blind.
4. If a request shows the design itself is ambiguous, it goes to the designer, and the resulting design change is human-gated like any other. QA revises the test against the amended design.

Every request and its outcome is logged against the node. Repeated disputes on the same node are a finding in themselves: usually a design statement that two readers interpret differently.

Test rule

Acceptance tests come from QA and are fixed for the developer; the developer may only request changes or propose additions, through the manager, and only QA revises existing ones. The developer runs only developer tests, and QA runs only acceptance tests. Developer tests are additions, never substitutes. Work is accepted on the manager’s own test run, not on the developer’s claim that the tests pass.

### Folder structure as policy

Repository layout is part of the design, and generated code erodes it fastest: a new `helpers` module beside an existing `utils`, a second home for config, files dropped wherever the agent happened to be working. Treat the structure as an explicit policy artifact rather than a convention that lives in the reviewer’s head.

- **Where it comes from.** The human reviewer states it: which directories own what, where new modules go, what may not be created. When a task needs something the map does not cover, the manager drafts the addition. Like any design or policy change, the manager proposes and a human ratifies; developers work only to the ratified map.
- **What it says.** An owner for each area of the tree, where each kind of new file belongs, and explicit prohibitions: no new utility module when one exists, extend an existing file before adding a sibling, no new top-level directories. Each rule gets a clause id, so a violation can cite it.
- **How it reaches the developer.** The map ships with every task, alongside the utility index from section 05. Where the tooling allows, paths are enforced as capabilities (write access limited to the directories the task touches) rather than requested as instructions.
- **How it is checked.** At the end of every developer iteration, before the work is accepted, diff the tree: new files and directories against the map, new functions against the utility index for near-duplicates. Almost all of this is mechanical and belongs in a script or CI rule, not in a model’s judgment. Violations go back to the developer with the clause they break. If the developer believes the map should allow the change, that goes up as a proposed amendment and is never applied silently.

Structure rule

The structure map is policy like any other: authored or ratified by a human, proposed but never ratified by an agent, and checked from the diff after each iteration rather than trusted from the developer’s report.

### Harness engineering as a module

The harness is everything around the model that makes it an agent: prompts, skills, tools, memory, the loop itself. The same model behaves very differently depending on it, so harness rules belong in the system as a first-class, user-specified module rather than as scattered prompt edits.

- **A harness profile, authored by the user.** A version-controlled file stating which rules apply at which point in the loop, the same way the structure map states where code goes.
- **Named hook points.** Before a task (what context, skills and tools the developer receives), at the end of each iteration (beside the structure and reuse checks), on a back-edge (tests failed, design underspecified), at a milestone or merge, and on demand. A rule or an improver runs only at the hooks it is attached to.
- **Improvers are plug-ins, run when asked.** An automatic harness optimiser, such as Google Research’s Harness² (propose candidate harness edits, probe them against a reference run, compose what helped), is one plug-in among others. It runs when the user triggers it or at a hook the user assigns, never continuously by default.
- **Output is a proposal with evidence.** An improver produces a harness diff plus the probe runs behind it. A human ratifies it into the profile, under the same boundary as design and policy changes.
- **Every change is attributed to a harness version.** Divergence rates, structure violations and acceptance survival are then comparable before and after a harness change, which is the only honest way to tell whether it helped.

Harness rule

The harness is tunable; the gates are not. An improver may rewrite how agents are prompted and equipped, at times the human chooses, but never what they are checked against: evals, blinding, capabilities, the structure map and policy sit outside its editable surface. Otherwise the cheapest way to raise a score is to loosen the check.

### Control flow

The graph has back-edges: tests fail, back to the developer; the design turns out to be underspecified, back to the designer. That second edge is where the thing rots, because if a developer can reinterpret the design unilaterally, the *ought* layer stops being authoritative.

Boundary

Code changes are machine-authorised. Design and policy changes are human-gated. An agent may propose an amendment; it may not ratify one. That is the one place a human must sit, and it is sufficient. Gating every handoff just makes the human a bottleneck at four points instead of one.

### Worth keeping from authority-based designs

The common alternative pattern is a role hierarchy: an overseer outranking a builder, a mediator whose ruling binds, escalation paths to the principal. Most of that does not survive contact with how subagents actually run, because rank is text in a context window the other agent never reads, and because “much of its value is presence” is a mechanism that works on humans who model being observed. A subagent runs identically whether an overseer exists or not.

Three things from that family are good independently of the hierarchy, and transfer:

#### The mandatory-consultation trigger

A well-specified list of decisions an agent may not make alone, written as conditions rather than as topics. Bring in the second opinion when:

- the decision is **expensive to unwind** — a data model, a storage or concurrency choice, an interface everything downstream commits to;
- being wrong would **surface late** rather than immediately, after work has piled on top of it;
- the choice is **algorithmic and its cost scales** with something that will grow;
- you notice you **reached for a familiar-looking answer without reasoning it through**.

The last one is the valuable one and the easiest to miss from the inside. These are conditions specific enough to cite and to check a decision against afterwards, which makes them the closest thing in that pattern to a real policy clause. Under-consultation is its own failure mode: work can look entirely on track and still rest on a call nobody qualified ever examined, and the agent who skipped the consultation is the one who judged it unnecessary.

#### Sharpen the trigger, don't carry the incident

When a call made alone turns out badly, the fix is to tighten the condition that should have caught it, not to add a prohibition about the specific thing that went wrong. Most prompt-tuning does the opposite and accumulates scar tissue: a list of past accidents that grows, dilutes attention, and generalises to nothing.

#### State what is not covered

A verification step that reports only pass or fail hides its own gaps. Requiring it to say explicitly what it tested and what it did not makes `unverified` visible at the agent layer, the same way eval coverage makes it visible at the node layer. It is the same state, caught earlier.

One more, from the same source and against its own grain: *do not fragment a job across a crowd of subagents when one can hold it coherently.* That line tends to appear inside the very configs that define a dozen roles.

The contrast

Authority-based designs specify **who defers to whom**. What matters is **what gets compared against what, and which boundaries are enforced rather than requested**. Those are nearly disjoint concerns, and the first is the one that works least well on models.

## 07 What is still unsolved

The honest list. Everything above is construction; these are research.

#### Structure is not intent

AST hierarchy (package, module, class, function) is free and always correct, and it is not the hierarchy anyone reasons in. The unit a reviewer wants to accept and forget is usually a behaviour: the retry path, how auth state threads through. Those span four files and own parts of several classes. They are not nodes in the tree.

#### Design is many-to-many; the interface is a tree

One design statement governs many nodes and one node serves several statements. A tree holds the code but cannot hold the design without duplicating statements across nodes or inventing nodes that exist only to own one.

#### Transitive invalidation

If a dependency changes, is acceptance of its caller void? Strictly yes. Practically, voiding everything transitively makes the tool useless after any edit to a shared utility. No clean answer exists.

#### Summaries good enough to decide on

A summary has to support the decision not to open the node, not merely help find it. That is a much higher bar than it looks, and it is the same bar the utility-reuse problem runs into.

#### Effect inference in Python

Reflection gives you maybe 60% of a contract. The missing part (does this write to disk, does it hit the network) is exactly the part review depends on, and static effect analysis in a dynamic language is hard.

#### Diff-to-node mapping across refactors

Showing only what changed in the context of what was already accepted means tracking node identity through renames and moves. Doable, fiddly, and the thing that makes staleness tracking either useful or infuriating.

## 08 Prior art

| Thing | What it proved | Why it did not win |
| --- | --- | --- |
| Code Bubbles | Expand/collapse function-level canvas works | Tried to be an IDE; optimised navigation, which was not the bottleneck |
| Sourcetrail | Code as an explorable expandable graph | Company shut down; same scope problem |
| JetBrains MPS | One AST, many projections including diagrams and tables | Text stops being the source of truth; loses git, grep, diff |
| Literate programming | Author-chosen granularity, named chunks expanded where wanted | Keeping narrative order in sync with code order is work nobody sustains |
| Visual dataflow (LabVIEW, Simulink, Blueprints) | Diagrams work as source for genuine dataflow domains | Caps out around 50 nodes; binary blobs make diff and review impossible |
| DO-178C / IEC 62304 traceability | Requirement-to-code linkage is achievable | Manual tagging and matrices cost a large fraction of project effort |
| Design by contract (Eiffel) | Executable intent attached to code units works and catches real bugs | Humans had to write every contract by hand, so almost nobody did |
| UML round-trip engineering | Code and model can be generated from each other in principle | Round-trip never held; the model drifted and became decoration |

### What is actually different now

Those attempts were not foolish and the people building them were not confused. Two conditions they depended on have changed, and most of the case for trying again rests on those two rather than on any new idea.

- **The bottleneck moved.** Code Bubbles and Sourcetrail optimised navigation and comprehension at a time when the person reading the code had usually written it and already held a model of it. That made them pleasant rather than necessary. A reviewer of generated code has no prior model and did not choose any of its structure. The same tool now points at a bottleneck that exists.
- **Derived layers became cheap.** Literate programming, UML models and traceability matrices all died of maintenance: a human had to keep the second representation in sync, forever. Generating a summary, a diagram and a contract per node per change now costs a fraction of a cent. The expense that killed those approaches is gone, which is why the rule here is that everything above the code is generated and disposable.
- **Contracts can be drafted rather than authored.** Design by contract asked every developer to write every precondition by hand. A model drafting them and a human ratifying the few that matter is a different cost structure for the same artifact.

Three things here are genuinely new rather than newly affordable:

- **Collapse as a verification record.** Folding exists everywhere and is a view preference everywhere. Keying acceptance to a content hash makes it a claim with an expiry date, which is what turns review into a tree walk with memoization.
- **Blind comparison as the signal.** Earlier tools showed you a description and asked you to trust it. Generating a description from code alone and diffing it against ratified intent produces a finding instead of an assertion. Nothing in the prior art does this, because before models there was nothing cheap enough to generate the second description.
- **It is not an IDE.** Every tool in the table above had to replace the editor and lost to decades of accumulated tooling. A review surface is a narrower slot with a weak incumbent, and it leaves code as the source of truth so git, grep and diff keep working. That is the specific failure of projectional editors and visual programming, avoided by scope rather than by cleverness.

Counterweight

The honest risk is that acceptance does not survive refactoring often enough to be worth recording, and that a blind summary disagrees with ratified intent often enough on wording alone that the divergence flag becomes noise. Both are measurable early, in steps 3 and 4 below, and both would sink it.

## 09 Build order

Cheap things first; each one is useful alone.

1. AST walk producing nodes with stable ids, signatures, source spans and content hashes. No interface yet.
2. Outline interface, expand to source, stable layout. Read only.
3. Acceptance state in a sidecar file, keyed to content hash. Staleness falls out of this for free, and this alone is already useful.
4. Blind AI summary per node, compared against the human-written one. The divergence flag is the first thing here that nothing else gives you.
5. Eval coverage mapped onto nodes, so `unverified` becomes visible.
6. Derived call-graph and dataflow views, at the levels where they mean something.
7. Peer approval, restricted to high-fan-in low-churn nodes, with a contested state.
8. Agent roles, one at a time, each entered only when a measured number says the previous arrangement plateaued.
9. Harness module: a user-authored profile with hook points, then improvers such as Harness² as on-demand plug-ins whose output is a ratified diff.

### Engine and interface stay separate

Put the engine (AST walk, hashing, the acceptance file, blind summaries) in a standalone library or command-line tool, separate from any UI. Every interface is then a thin layer over the same core: a VS Code extension first, and later a desktop app or a web view for peer sign-off on pull requests, without rewriting anything underneath. Step 1 above already asks for this, since it is the engine with no interface at all. Section 10 sets out how the first of those interfaces, the VS Code extension, runs the engine and where its output lives.

The through-line: make the human layer a small, stable, ratified specification; make everything else derived; point models at checking rather than asserting. The interface is a delivery mechanism for that, and none of it depends on how many agents run.

Open questions worth revisiting before building: whether acceptance survives a refactor often enough to be trusted, and whether a blind summary is actually precise enough that its disagreement with the design means something rather than just being noise.
## 10 Delivery: a local engine behind a VS Code extension

The engine runs on the developer’s machine; the repository is the only thing shared.

The extension does not analyse anything itself. It installs the engine, runs it on the workspace, and displays what the engine wrote. Everything the team needs to share travels through git as ordinary files, so there is no separate sync step, server or push mechanism to build.

### How it runs

1. **Install.** The extension ships as platform-specific VSIX packages (`vsce package --target win32-x64`, `darwin-arm64`, `linux-x64` and so on), each with the engine binary bundled. Where bundling is not possible, the extension downloads the binary from the project’s releases on first activation, verifies its checksum and keeps it in the extension’s global storage. If the engine is written in Python it ships frozen (PyInstaller or Nuitka) or in an environment the extension manages with `uv`, never relying on whatever interpreter the user happens to have.
2. **Trigger.** One command, *Review: Analyse workspace*, available from the outline view’s title bar, the status bar and the command palette. It spawns the CLI as a child process, streams its log to an output channel and shows progress with a cancel button. It refuses to run in a workspace the user has not trusted.
3. **Incremental by hash.** The engine walks the AST, hashes every node and sends only nodes whose hash has changed to a model. The first run on a large repository is slow and costs money; every run after it touches only what changed. Model API keys live in VS Code’s secret storage, never in settings or in the repository.
4. **Output.** The engine writes into `.review/` at the workspace root. The extension watches that folder and redraws when it changes. It never writes review state on its own except through the engine, so the CLI, the extension and CI cannot disagree about the format.
5. **Sharing.** The files under `.review/` that belong in git (next section) are committed and pushed with the code, in the same commit as the change they describe. The extension may stage them through VS Code’s git API; it never commits or pushes on the user’s behalf.
6. **CI.** The same CLI runs in a GitHub Actions workflow on every pull request. The check fails when acceptance state is stale against the changed nodes, when a node needs correction, or when the structure check finds a violation, and it reports each finding as an annotation on the line it concerns. This is what keeps a developer who skips the button from merging unreviewed state.

### What lives where

| Path | Contents | Written by | In git |
| --- | --- | --- | --- |
| `.review/ought/<module>.md` | Ratified summaries, one file per module, one section per node | Human, from an agent draft | Yes |
| `.review/acceptance.json` | Node id → accepted content hash, reviewer, time | Engine, on a human’s accept | Yes |
| `.review/structure.yaml` | Structure map with clause ids (section 06) | Human | Yes |
| `.review/harness.yaml` | Harness profile and hook points (section 06) | Human | Yes |
| `tests/acceptance/` | Acceptance tests, tagged by origin | QA agent, read-only to the developer | Yes |
| `.review/cache/is/` | Blind summaries, keyed by content hash | Engine | No |
| `.review/cache/graph.json` | Call-graph and dataflow data | Engine | No |
| `.review/cache/runs/` | Tool-call traces from agent runs | Engine | No (CI keeps them as build artifacts) |

Commit rule

Commit what a human authored or ratified. Regenerate everything else. A blind summary is rewritten on every change, so committing it puts a second, noisier diff beside every real one and fills pull requests with reworded prose: the review cost this design exists to remove. If a team wants to share the summary cache to save model cost, that belongs in a CI cache keyed by content hash, not in the repository.

### Formats

- **Markdown for what people read.** Ratified summaries are markdown because they diff and review cleanly in a pull request. Each node’s section starts with an anchor carrying its stable id, such as `<!-- node: billing.retry:with_backoff -->`, so a rename moves the section rather than orphaning it.
- **JSON or YAML for state.** Acceptance, approval, contested status and coverage are never parsed out of prose. A sentence is for a reviewer; a field is for the engine.
- **One static viewer for graphs.** The engine writes graph data as JSON. The viewer is a single HTML and JavaScript page that reads it, so the page never changes and the data can be regenerated at will. The same page opens inside VS Code, in a browser, and later in the pull-request sign-off view.

### Blinding at the engine boundary

Putting ratified summaries in the repository puts them beside the code, where any agent with read access to the folder can see them. So the steps that must be blind are not agents with repository access at all. The engine extracts the source text of a node and sends only that text to the model that writes the *is* summary. QA receives the ratified design and the structure map and is never given the source tree. Blinding is a property of what the CLI sends, which is the tool-layer enforcement section 02 asks for.

### Interface surfaces

- **Explorer.** A file decoration provider marks each file with a badge and a colour for its highest-precedence state (below).
- **Outline.** A tree view of modules, classes and functions, the read-only outline of build step 2, with a coloured icon per node.
- **Editor.** Gutter decorations over each node’s source range, and code lenses above each function: *Accept*, *Compare with ought*, *Show in graph*.
- **Graph.** A webview panel running the static viewer. Scripts are bundled with the extension (Cytoscape.js with an ELK layout for stability) because the webview’s content security policy blocks CDNs.
- **Pull request.** CI annotations and one summary comment per run.

### Colour coding

States follow GitHub’s colour semantics (its Primer design system), so a reviewer moving between a pull request on GitHub and the editor reads every colour the same way in both. There are two axes:

- **Change**, from git: what happened to a file or node relative to the merge base with the default branch, the same comparison GitHub shows in a pull request.
- **Review**, from the engine: where the node stands against its design, its evals and its acceptance.

#### Change states

| State | Meaning | Badge | Octicon | Primer token | Light | Dark |
| --- | --- | --- | --- | --- | --- | --- |
| Created | New file or node since the merge base | `A` | `diff-added` | `success.fg` | `#1a7f37` | `#3fb950` |
| Edited | Content hash changed since the merge base | `M` | `diff-modified` | `attention.fg` | `#9a6700` | `#d29922` |
| Deleted | Removed since the merge base | `D` | `diff-removed` | `danger.fg` | `#d1242f` | `#f85149` |
| Renamed or moved | Same node identity, new path or name | `R` | `diff-renamed` | `fg.muted` | `#59636e` | `#9198a1` |

#### Review states

| State | Meaning | Badge | Octicon | Primer token | Light | Dark |
| --- | --- | --- | --- | --- | --- | --- |
| Needs correction | Diverges from its ratified summary, fails an acceptance test, or breaks a structure clause | `!` | `x-circle` | `danger.fg` | `#d1242f` | `#f85149` |
| Unverified | No eval covers it, or only developer tests do | `?` | `question` | `severe.fg` | `#bc4c00` | `#db6d28` |
| Contested | Reviewers could not agree on its summary | `C` | `comment-discussion` | `sponsors.fg` | `#bf3989` | `#db61a2` |
| Stale | A dependency changed after it was accepted | `S` | `sync` | `accent.fg` | `#0969da` | `#4493f8` |
| Accepted | Content hash matches the accepted hash | `✓` | `check-circle` | `done.fg` | `#8250df` | `#a371f7` |

Pin these values to the `@primer/primitives` release the extension is built against and update them deliberately, not by copying from a screenshot.

#### Rules

- **One colour per item, highest precedence wins.** A file or node shows a single state: needs correction, then unverified, then contested, then created, edited and renamed, then stale, then accepted. The tooltip lists every state that applies. Needs correction and unverified sit at the top and use the two strongest colours because section 01 asks for `unverified` to carry the same visual weight as `diverges`.
- **Colour never carries meaning alone.** Every state has its badge and its icon as well, because red and green are the pair colour-blind reviewers most often cannot separate. Deleted and needs correction share GitHub’s red; the `D` and `!` badges and their icons tell them apart, and deleted items appear only in the outline, the graph and the pull request, since the file no longer exists in the explorer.
- **Accepted is quiet.** It gets a badge and an icon but no tinted label. Most of a healthy tree is accepted, and colouring all of it would drown the states that need attention. *Collapse it and move on.*
- **Colours are theme colours, not hard-coded values.** The extension declares each state under `contributes.colors` in its manifest with light, dark and high-contrast defaults set to the values above, and refers to them by id everywhere. A user’s theme can then override them, and the graph webview reads the same ids as CSS variables (`--vscode-reviewSurface-created`), so the editor and the graph can never drift apart.

```json
"contributes": {
  "colors": [
    {
      "id": "reviewSurface.created",
      "description": "Files and nodes created since the merge base",
      "defaults": { "light": "#1a7f37", "dark": "#3fb950", "highContrast": "#3fb950", "highContrastLight": "#1a7f37" }
    },
    {
      "id": "reviewSurface.needsCorrection",
      "description": "Nodes that diverge from their design, fail acceptance, or break a structure clause",
      "defaults": { "light": "#d1242f", "dark": "#f85149", "highContrast": "#f85149", "highContrastLight": "#d1242f" }
    }
  ]
}
```

- **Markdown carries labels, not colours.** GitHub’s markdown renderer does not reliably colour text, so the `.review/` files store states as words and fields. In the pull-request summary comment, the two blocking states use GitHub’s alert blocks: `[!CAUTION]` (red) lists nodes that need correction and `[!WARNING]` (amber) lists unverified ones. Everything else goes in a plain table.

Delivery rule

The engine decides every state; the extension and CI only display it. If the same node could be coloured differently in the editor and on the pull request, reviewers would stop trusting either, so there is one engine, one output folder and one set of colour ids.
