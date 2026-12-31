# The Review Surface

A review tool for AI-generated code in Python and about 80 other languages. For every package, module, class and function it compares:

- **Is**: what the code does. An AI writes this from the code alone and never sees the design.
- **Ought**: what the code should do. A person writes and approves this in `.review/ought/*.md`.
- **Checked**: tests, split into `acceptance` (from the design) and `developer`.

Where they disagree is the finding. This catches code that passes its own tests but does not follow
the design.

## Try It

Pick whichever suits you. The four demo projects in `demos/` have bugs planted in them; the answers
are in `demo_seeds/`, so look at the results before you open them.

**1. Look at the results, with nothing to install.** The
[demo site](https://mochi-bunny.github.io/expoview/) shows real Claude reviews of all four demos.
Start with Corner shop, which has a front end, API, database and background jobs.

**2. Use it in VS Code.** Install
[Review Surface from the Visual Studio Marketplace](https://marketplace.visualstudio.com/items?itemName=MeghaManoj.review-surface).
You need Python 3.11 or later. Clone this repository, open a demo folder such as
`demos/demo-repo-four` in VS Code, then press `Cmd+Shift+P` (`Ctrl+Shift+P` on Windows and Linux) and run:

1. **Review: Analyse workspace.** It asks which AI to use; **Offline** needs no key but writes
   placeholder summaries. To use your own key, run **Review: Set API key** first.
2. **Review: Open graph** to see the results, then click a red item.

More in [VS Code Extension](#vs-code-extension).

**3. Use it in your browser with GitHub Codespaces.** Nothing is installed on your computer.

1. On this repository's GitHub page, click **Code > Codespaces > Create codespace on main**.
2. To use your own AI key, add it first under GitHub **Settings > Codespaces > Secrets**, named
   `ANTHROPIC_API_KEY`, `GEMINI_API_KEY` or `SARVAM_API_KEY`, and allow this repository.
3. In the codespace's terminal:

   ```bash
   cd engine && pip install -r requirements.txt
   revsurf analyse ../demos/demo-repo-four --offline            # no key needed
   revsurf analyse ../demos/demo-repo-four --provider gemini    # or anthropic, sarvam
   revsurf serve ../demos/demo-repo-four --port 8000
   ```

4. Codespaces offers to open port 8000. Add `/viewer/index.html` to the address.

You can also install the extension in the codespace from its Extensions view, then use
**File > Open Folder** to open `demos/demo-repo-four`. The agent loop's code fixes need Claude, so
for those use `--provider anthropic` with an API key. The Codespaces steps have not been tested yet.

The rest of this page covers the terminal in more detail.

Third-party libraries, AI services and how this was built are listed in [CREDITS.md](CREDITS.md).

## Quick Start

You need:

- Python 3.11 or later, and [uv](https://docs.astral.sh/uv/) or pip
- One AI option: [Claude Code](https://code.claude.com/docs) installed and logged in, or an API
  key for Gemini, Anthropic or Sarvam
- Node.js and VS Code, only for the extension

**1. Install the engine.** Run every command below from `engine/`.

```bash
cd engine
uv sync --extra dev
```

Without uv, use pip and the pinned versions in `engine/requirements.txt` instead:

```bash
cd engine
python3 -m venv .venv && source .venv/bin/activate     # Windows: .venv\Scripts\activate
pip install -r requirements.txt        # or requirements-dev.txt, to also run the tests
```

`requirements.txt` includes the AI SDKs and the local server. A minimal engine — parsing,
checks and export, with no AI (analyse with `--offline`) — installs with
`engine/requirements-core.txt` or `pip install revsurf`. The AI extras can be added later with
`pip install 'revsurf[ai]'`. See [docs/04_host_contracts.md](docs/04_host_contracts.md) for how
tools other than this repository's extension embed the engine.

Then type `revsurf` where the commands below say `uv run --extra dev revsurf`.

**2. Analyse a demo.** This one uses your Claude Code login. To use an API key instead, see
[Choose the AI Provider](#choose-the-ai-provider).

```bash
uv run --extra dev revsurf analyse ../demos/demo-repo-three --provider claude-code
```

**3. See the results.** Start the viewer, then open http://localhost:8000. Press `Ctrl+C` to stop it.

```bash
uv run --extra dev revsurf serve ../demos/demo-repo-three
```

Click a red item to open its card. Compare **Is** with **Ought** in the panel on the right, then
**Accept**, **Contest** or **Comment**. Drag the bar beside an open card to change its width.

**4. Let the agents fix something** (optional). Your code is not changed; the fix is saved as a patch.
See [Agent Loop](#agent-loop).

```bash
uv run --extra dev revsurf loop lending.loans:next_reader ../demos/demo-repo-three --provider claude-code
```

**Just want to see it run without an AI?** Use `--offline` instead of `--provider claude-code` in
step 2. The summaries are then placeholders, not real AI output.

## What the Marks Mean

| Mark | State | Meaning |
|---|---|---|
| `!` | Needs correction | It differs from its design, fails an acceptance test, or breaks a structure or layer rule |
| `?` | Unverified | No acceptance test covers it |
| `C` | Contested | A reviewer disagrees with it |
| `A` | New | No problems found, but nobody has accepted it yet |
| `M` | Edited | It changed after someone accepted it |
| `S` | Stale | Something it uses changed after it was accepted |
| `✓` | Accepted | A reviewer agreed with this exact version. A file or folder is accepted when a reviewer accepted it, or everything inside it was accepted |

The AI checks can be wrong. Read the finding before you act on it.

## Demos

| Demo | What it is | Try the loop on |
|---|---|---|
| `demos/demo-repo` | Billing and ledger | `billing.retry:with_backoff` |
| `demos/demo-repo-two` | A small online shop | `catalog.stock:reserve` |
| `demos/demo-repo-three` | A lending library | `lending.loans:next_reader` |
| `demos/demo-repo-four` | An online shop: JavaScript front end, Python API, TypeScript worker | `backend.services.orders:cancel_order` |

Each has problems planted in it. The expected results are in `demo_seeds/`, outside the demos so
the agents cannot read them. Look at the results before you open them.

## Use It on Your Own Project

Your project can be in any common language, or a mix. You can analyse it as it is:

```bash
uv run --extra dev revsurf analyse /path/to/project --provider claude-code
uv run --extra dev revsurf serve /path/to/project
```

Virtual environments are skipped, whatever they are called. So are folders called `tests`, `site`,
`extension` and `node_modules`.

You get summaries, the graph and the structure checks. To compare the code with a design, add these
files to your project. All of them are optional.

**Designs**, in `.review/ought/<any name>.md`. The comment says which item the text is about, written
as `package.module:function`, `package.module:Class.method`, or just `package.module`.

```markdown
Design-Version: v1
Ratified-By: Your Name

<!-- node: shop.cart:total -->
## total
`total(prices)` adds up the prices. An empty list gives 0. A negative price raises ValueError.
```

Include the function's arguments and exact numbers. QA writes tests from this text alone.

**Structure rules**, in `.review/structure.yaml`:

```yaml
version: "v1"
writable_paths:          # folders the developer agent may edit, by package
  shop: ["shop"]
forbidden_imports:
  - from: "shop"
    to: "admin"
    clause_id: "S-LAYER-01"
    reason: "The shop must not depend on admin code"
layers:                  # written by analyse as "proposed"; see Layers below
  "shop/web":
    layer: "Front end"
    status: "proposed"
    clause_id: "L-01"
    confidence: "high"
    evidence: "3 files: the code changes the web page"
  "shop/jobs.py": "Background jobs"   # a plain line you write yourself counts as approved
layer_rules:             # optional: replaces the default layer rules
  - from: "Front end"
    to: "Data"
    clause_id: "L-RULE-01"
    reason: "Pages must reach the data through the API"
```

**Layers.** The tool puts every file in a layer: Front end, API, Logic, Data, Background jobs or
Operations. It goes by what the code does, not what it is called: the file type, then what the code
uses (a web server, SQL, the browser's page, a scheduler), then words in its own code. Files with no
clear sign are placed by their links: one used only by front-end code is front end, and one used by
the API that uses the data layer is logic. Folder and file names count for little. Anything still
unclear is Logic. Each file shows why it was placed where it is. The graph opens on
the layers when a project has more than one; click a layer to see only its files and what they use.
Use **Folders** to group by folder instead. A layer name you write under `layers:` is used as is.

**The layer map.** `analyse` saves its guesses under `layers:` in `.review/structure.yaml` as
**proposed** entries, each with a clause id, a confidence (high, medium or low) and the evidence. A
folder gets one entry when all its files share a layer; otherwise it is split. Check them, edit any
that are wrong, then approve them:

```bash
revsurf layers ../demos/demo-repo-four                         # list the map
revsurf layers ../demos/demo-repo-four --approve backend/api   # approve one entry
revsurf layers ../demos/demo-repo-four --approve-all
```

You can also click **Approve** on a layer's page in the graph, in `serve` or in VS Code. Approvals
record your git name. Approved entries are never changed by the tool; proposed ones are refreshed
when the code changes, and new folders are proposed on the next `analyse`. Files no entry covers are
listed as "not in the map". The rest of `structure.yaml`, including your comments, is left as it is.

**Layer rules.** Calls between layers are checked against rules: by default, pages must not use the
Data layer directly, the Data layer must not call pages or the API, and business code must not depend
on pages or the API. Set your own under `layer_rules:`, or `layer_rules: []` for none. A break between
two approved layers needs correction, with the rule's clause id. A break that rests on a proposed
layer is only shown, so a guess never turns something red.

**Tests**, in `tests/acceptance/test_*.py` and `tests/developer/test_*.py`. The comment links a test to
the item it covers:

```python
from shop.cart import total


# revsurf: node=shop.cart:total
def test_total_of_nothing_is_zero() -> None:
    assert total([]) == 0
```

Tests must be plain functions: pytest fixtures and parametrised tests do not work. They run in the
engine's Python environment, so packages your project needs must be installed there too.

**Other languages.** Put a command that runs one test file in `.review/tests.yaml`, and a comment with
`revsurf: node=<item>` in each test file. The file passes if the command succeeds.

```yaml
acceptance: node --test {file}
developer: npx vitest run {file}
```

Node ids are the path with dots and no extension, such as `web.cart:Cart.total`. If two files would
get the same id, such as `util.c` and `util.h`, the extension is added: `util_c`. The agent loop
(`revsurf loop`) can only change Python code.

Commit everything in `.review/` except `cache/`, which holds generated results. Add `.review/cache/`
to your `.gitignore`.

## Commands

| Command | What it does |
|---|---|
| `analyse` | Reads the code, runs the tests, writes the summaries and checks for drift |
| `serve` | Opens the viewer on your computer and saves reviews |
| `design` | Works out a new feature with you and writes a design document, an SRS and a plan |
| `loop` | Runs the QA, developer and manager agents on one function |
| `accept`, `contest`, `comment` | Records a review from the terminal |
| `layers` | Lists the layer map, and approves entries with `--approve` or `--approve-all` |
| `check` | Exits with an error if anything needs correction, for use in CI |
| `export` | Writes the results as JSON files for a website |

Add `--help` to any command to see its options.

## Choose the AI Provider

`analyse`, `design` and `loop` take `--provider`:

| Provider | Needs | Models |
|---|---|---|
| `anthropic` (default) | `ANTHROPIC_API_KEY` | Claude Haiku and Sonnet |
| `claude-code` | A local Claude Code login | Claude Haiku and Sonnet |
| `gemini` | `GEMINI_API_KEY` from [Google AI Studio](https://aistudio.google.com/apikey) | Gemini Flash-Lite and Flash |
| `sarvam` | `SARVAM_API_KEY` from [Sarvam](https://dashboard.sarvam.ai) | Sarvam 105B Conversations and 105B |
| `opencode` | The [OpenCode](https://opencode.ai) CLI, logged in with `opencode auth login` | Whatever model your opencode configuration selects — any API OpenCode supports |

To use a key, put it in a file named `.env` in this folder. Git ignores it.

```
GEMINI_API_KEY=your-key-here
```

The tool does not read `.env` itself. Load it for one command like this, from `engine/`:

```bash
(set -a; . ../.env; set +a; uv run --extra dev revsurf analyse ../demos/demo-repo-three --provider gemini)
```

With `gemini` on the free tier or with `sarvam`, run one analysis at a time. The tool waits and retries when it hits the rate
limit, and prints a line saying how long it is waiting. The `anthropic` option has not been tested with a real key yet.

Gemini and Sarvam models and prices are set in `engine/src/revsurf/config.py`. On Gemini's free tier, Google
may use what you send to improve its products, so use a paid key for private code. Summaries are
regenerated when the provider changes.

## Design a New Feature

`design` is a conversation in the terminal. It comes before the agent loop and never changes your
code.

```bash
cd engine
uv run --extra dev revsurf design ../demos/demo-repo-four --provider claude-code --name wishlist
```

Two agents work with you:

- **The designer** talks with you, keeps the feature list, and checks each feature against your
  policy and approved designs. It never sees your code.
- **The researcher** reads the code when the designer asks. It reports whether a feature already
  exists, what adding it could break and what has to change. It cannot edit anything.

1. Describe what you want, then answer the designer's questions. Say which features you agree to and
   which to drop.
2. Type `/draft`. The designer writes the design document and the SRS (the detailed requirements).
3. Read `srs.md`. Ask for changes and draft again, or edit the file yourself.
4. Type `/approve`, then `yes`. The "Behaviour to Approve" section of the SRS becomes the approved
   design in `.review/ought/`, and the SRS goes to the manager.
5. The manager splits it into ordered tasks, each with a `revsurf loop` command. Run them one at a
   time, and apply each patch before you start the next.

`/features` shows the list. `/quit` saves, and the same command continues later. A feature that breaks
a rule cannot be drafted until you change the feature or the rule.

Everything is saved in `.review/design/<name>/`:

| File | What it is |
|---|---|
| `research/F1.md` | The researcher's instructions for one feature |
| `design.md` | The design document, in plain words |
| `srs.md` | The requirements you approve |
| `plan.md`, `tasks.json` | The manager's tasks |
| `session.json` | The conversation. Leave it out of git if it is private |

Put rules the agents should follow in `.review/policy.md`, such as "Orders must never be deleted".
The file is optional.

The researcher can search the whole project with `claude-code` or `anthropic`. With `gemini` and
`sarvam` it gets only the parts of the code most likely to matter.

## Agent Loop

`loop` runs QA → developer → manager on one function:

```bash
cd engine
uv run --extra dev revsurf loop billing.retry:with_backoff ../demos/demo-repo --provider claude-code
```

Each agent answers for its own tests:

1. **QA** writes acceptance tests from the design. It never sees the code or the developer's tests.
2. **The developer** changes the code, and writes and runs only its own tests in `tests/developer/`.
   It can read QA's tests but not run or edit them, and it can propose up to 3 extra ones.
3. **The manager** runs each proposed test and checks it against the design. Only approved ones join
   QA's tests, as `tests/acceptance/test_proposed_*.py`.
4. **QA's tests** run, without the developer's.
5. **The manager** does not trust the developer's report. It reruns both kinds of test itself and
   runs the structure check and the reuse check, which fails work that nearly copies existing code
   (`U-DRY`). If all pass and the feature works as designed, it ends the loop.

Failed tests, and the rule a change breaks, go straight back to the developer, up to 3 tries in total. After that, or if the design
itself is unclear, the manager explains the problem so a human can decide.

The agents work on a temporary copy, so your project is not changed. If they change anything, the
result is saved as `.review/cache/loop-changes.patch`. Read it, then apply it from the project
folder with `patch -p1 < .review/cache/loop-changes.patch`.

If a loop is interrupted, run the same command again: it continues from the next step. The step that
was running starts over. A finished loop starts again, and so does an interrupted one if your code,
tests, design or task changed since. Use `--restart` to ignore the saved progress.

The developer runs through an agent backend, so it can edit code with `claude-code`,
`anthropic` and `opencode`. With the other providers it has no tools and reports that it is
blocked. Tests run on your
computer and may be written by a model. They get no API keys, but they are not sandboxed.

### Role Memory

After a loop, each agent may propose up to two lessons for its own notes in `.review/agents/`
(`qa.md`, `developer.md`, `manager.md`). Each lesson must cite something the engine recorded, such as
a test that failed after an edit. The manager then accepts or rejects it. A lesson that would change
the design is not saved; it is reported for a person to decide. The next loop puts the saved lessons
in that agent's prompt. Most loops teach nothing new, so expect no change most of the time.

These files are updated in your real project, so review and commit them like code. You can edit them
or add your own notes, which are never removed. Lessons are marked for checking when the code they
came from changes. A lesson that goes 20 analysis runs without use, no longer fits or is replaced
moves to `.review/agents/archive/`, which agents never read. QA is asked only about its own
passing tests and never sees code. This adds up to four AI calls per loop; `--no-memory` turns it
off, and `--offline` never saves lessons.

## VS Code Extension

**Install it from the Visual Studio Marketplace:**
[Review Surface](https://marketplace.visualstudio.com/items?itemName=MeghaManoj.review-surface).
In VS Code, open the Extensions view, search for **Review Surface** (publisher Megha Manoj) and click
**Install**, or run:

```bash
code --install-extension MeghaManoj.review-surface
```

It includes the engine, so you only need Python 3.11 or later on your computer, plus one AI option
(below). The Marketplace version can be behind this repository; to try the latest code, run the
extension from source.

**Run it from source.** This needs this repository's engine installed
(`cd engine && uv sync --extra dev`), or `revsurf` on your PATH.

```bash
cd extension
npm install && npm run compile
```

Then open the `extension/` folder itself in VS Code and choose **Run > Start Debugging** (`F5`, or
`Fn+F5` on a Mac). A second window opens. In that window, open a project that has a `.review/` folder,
such as `demos/demo-repo-three`, and press `Cmd+Shift+P` (`Ctrl+Shift+P` on Windows and Linux):

1. Run **Review: Analyse workspace**.
2. Run **Review: Open graph**, or click the Review Surface icon in the left bar for the outline.

If VS Code asks you to select a debugger, a different folder is open.

The first analysis asks which AI to use:

- `claude-code` uses the Claude Code login on that computer.
- `gemini`, `anthropic` and `sarvam` use your own API key, kept in VS Code's secure storage. Run
  **Review: Set API key** or **Review: Delete API key** to change it.
- `offline` uses no AI, so its summaries are placeholders.

Change it later with **Review: Choose AI provider**. To review an item, use **Accept**, **Contest** or
**Comment** in the graph tab, or right-click it in the outline. To approve a layer, open it in the
graph and click **Approve**. None of these call an AI. The **?**
button, or **Review: How it works**, explains what everything means. The agent loop runs only from
the terminal.

**Finding your way.** The outline on the left lists the layers and the files as trees: click a
name to show it in the graph and open it, or click its arrow (or press the right and left arrow keys)
to open and close it without moving the graph.

## What It Sends and Saves

**What goes to the AI provider you choose.** Nothing is sent with `--offline` or `--no-ai`.

| Agent | Sent | Never sent |
|---|---|---|
| Blind summary | The code, with comments and docstrings removed | The design, tests, other summaries |
| Drift check | The summary and the approved design | The code |
| QA | The approved design | The code and the developer's tests |
| Developer (Claude only) | The task, design and test results. It reads and edits files in a temporary copy of the project | Nothing outside that copy |
| Manager | The change, both sets of test results and the check results | |
| Designer and researcher | Your messages, the policy and designs. The researcher reads the code | |

Each provider handles what it receives under its own terms. On Gemini's free tier, Google may use it
to improve its products, so use a paid key for private code. With `claude-code`, work goes through
your own Claude Code login and account.

**What runs on your computer.**
- `analyse` runs the project's tests, and the agent loop runs tests the agents write. Only use the
  tool on projects you trust: tests run without a sandbox.
- The agent loop works in a temporary copy and never changes your code. It saves its change as a
  patch, `.review/cache/loop-changes.patch`, for you to read and apply.

**What it writes in the reviewed project.**
- `.review/cache/`: the results database, the exported graph data and the loop's patch. Git can
  ignore this folder.
- `SUMMARY.md` in each code folder, unless you use `--no-markdown`.
- `.review/structure.yaml`: the proposed layer map, in its `layers:` block only.
- `.review/acceptance.json` and `.review/feedback.json`: reviews, with the reviewer's git name.
- `.review/agents/`: each agent's notes, after a loop.
- `.review/design/<name>/`: a design session, including your conversation in `session.json`.
- `.review/ought/`: a design, only when you approve one.

**Keys.** The tool reads keys from environment variables and never writes them anywhere. The VS Code
extension keeps them in VS Code's secure storage.

**No warranty.** The AI can be wrong, both in summaries and in fixes. Treat its output as a review aid,
and read a patch before applying it.

## Summary Files

`analyse` also writes a `SUMMARY.md` in each code folder, describing the folder, its files and their
functions. It never replaces a `SUMMARY.md` you wrote yourself. Use `--no-markdown` to turn this
off; `--offline` and `--no-ai` runs do not write them.

## Where Reviews Are Saved

**Accept**, **Contest** and **Comment** save to the reviewed project, in `.review/acceptance.json` (current
state) and `.review/feedback.json` (history), under your git name. Use `serve --reviewer "Name"` to
change it. If you commit and publish these files, the names and comments are public. A published site
shows feedback but cannot save it.

## Work on This Repository

- `engine/`: the Python library `revsurf` and its command line.
- `viewer/`: the graph viewer, plain HTML, CSS and JavaScript. `site/viewer/` is a copy.
- `extension/`: the VS Code extension.
- `site/`: the GitHub Pages site, with exported results for each demo in
  `site/data/<demo>/`. `site/projects.json` lists the demos.
- `demos/` and `demo_seeds/`: sample projects and their expected results.
- `docs/`: design note, architecture, prompt caching guide, host contracts and open questions.
- `.github/workflows/`: `ci.yml` runs lint and tests. `review.yml` analyses the demos and
  publishes the site. It needs a `GEMINI_API_KEY` secret to run the AI; without one it publishes the
  results already saved in `site/data/`.

Run the checks from `engine/`:

```bash
uv run --extra dev pytest
uv run --extra dev ruff check .
uv run --extra dev lint-imports
```
