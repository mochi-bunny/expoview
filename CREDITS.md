# Credits and Disclosure

The Review Surface was built between 24 and 31 December 2026 for the Zyrelyx Global AI Hackathon.
This file lists everything in it that we did not write ourselves.

## How It Was Built

- **Written by:** Megha and Arvindh
- **AI coding help:** the code, prompts, documents and demo projects were written with the help of
  [Claude Code](https://claude.com/claude-code), Anthropic's coding assistant. Commits it helped
  with say `Co-Authored-By: Claude` in the git history.
- **Design notes:** the design and architecture notes in `docs/` were written during the same window.
- **Demo projects:** the four projects in `demos/` were written for this project. Their bugs were
  planted on purpose, and each one is listed in `demo_seeds/`.
- **Icon and viewer:** the extension icon and the graph viewer (`viewer/`) were made for this
  project. The viewer uses no outside JavaScript, CSS or fonts.

## AI Services and Models

The tool sends work to the AI provider the user chooses. None of these models were trained or
changed by this project.

| Service | Used for | Models |
|---|---|---|
| [Anthropic Claude](https://www.anthropic.com), through the API, [Claude Code](https://claude.com/claude-code) or the [Claude Agent SDK](https://github.com/anthropics/claude-agent-sdk-python) | Every agent; the provider family the agent loop was built on | Claude Haiku 5.5, Claude Sonnet 5.6 |
| [Google Gemini](https://ai.google.dev) | Every agent except code editing | Gemini 3.5 Flash-Lite, Gemini 3.8 Flash |
| [Sarvam AI](https://www.sarvam.ai) | Every agent except code editing | Sarvam 105B Conversations, Sarvam 105B |
| [OpenCode](https://opencode.ai) | Code editing in the agent loop, with whatever provider the user's opencode configuration selects | Any model OpenCode supports |

The results on the demo site come from real runs with Claude Haiku 5.5 and Claude Sonnet 5.6.

## Python Libraries Used by the Engine

| Library | Version | Licence | Used for |
|---|---|---|---|
| [Typer](https://github.com/fastapi/typer) | 0.29.5 | MIT | The `revsurf` command line |
| [Pydantic](https://github.com/pydantic/pydantic) | 2.14.4 | MIT | Data types and validation |
| [NetworkX](https://networkx.org) | 3.7 | BSD-3-Clause | The code graph, cycles and tiers |
| [Radon](https://radon.readthedocs.org) | 6.0.1 | MIT | Code complexity |
| [PyYAML](https://pyyaml.org) | 6.0.5 | MIT | Reading and writing `.review/` files |
| [Anthropic Python SDK](https://github.com/anthropics/anthropic-sdk-python) | 2.25.0 | Apache-2.0 | Calling Claude with an API key |
| [Claude Agent SDK](https://github.com/anthropics/claude-agent-sdk-python) | 0.2.205 | MIT | Calling Claude through Claude Code |
| [HTTPX](https://github.com/encode/httpx) | 0.29.0 | BSD-3-Clause | Calling Gemini and Sarvam |
| [LangGraph](https://github.com/langchain-ai/langgraph) | 1.3.6 | MIT | The agent loop's steps and routing |
| [langgraph-checkpoint-sqlite](https://github.com/langchain-ai/langgraph) | 3.2.0 | MIT | Saving and resuming the agent loop |
| [tree-sitter](https://tree-sitter.github.io/tree-sitter/) | 0.27.0 | MIT | Reading code in languages other than Python |
| [tree-sitter-language-pack](https://github.com/Goldziher/tree-sitter-language-pack) | 0.13.0 | MIT or Apache-2.0 | Grammars for about 80 languages. Each grammar keeps its own licence |
| [FastAPI](https://github.com/fastapi/fastapi) | 0.168.4 | MIT | The local server for `revsurf serve` |
| [Uvicorn](https://github.com/Kludex/uvicorn) | 0.58.0 | BSD-3-Clause | Running that server |

These bring in further packages of their own, such as LangChain Core, AnyIO and certifi. The full
pinned list is in `engine/requirements.txt` and `engine/uv.lock`.

## Packages Bundled in the VS Code Extension

The `.vsix` includes these packages so the extension can run without installing them. Each one's
licence file is included in the package.

| Package | Version | Licence |
|---|---|---|
| [AnyIO](https://github.com/agronholm/anyio) | 4.16.0 | MIT |
| [certifi](https://github.com/certifi/python-certifi) | 2026.11.20 | MPL-2.0 |
| [h11](https://github.com/python-hyper/h11) | 0.16.0 | MIT |
| [HTTP Core](https://github.com/encode/httpcore) | 1.0.9 | BSD-3-Clause |
| [HTTPX](https://github.com/encode/httpx) | 0.29.0 | BSD-3-Clause |
| [idna](https://github.com/kjd/idna) | 3.22 | BSD-3-Clause |
| [PyYAML](https://pyyaml.org) | 6.0.5 | MIT |
| [typing_extensions](https://github.com/python/typing_extensions) | 4.16.0 | PSF-2.0 |

The extension downloads the Anthropic SDK and tree-sitter language support from PyPI the first
time they are needed. It doesn't bundle them.

## Development Tools

| Tool | Licence | Used for |
|---|---|---|
| [uv](https://github.com/astral-sh/uv) | MIT or Apache-2.0 | Managing the engine's packages |
| [pytest](https://docs.pytest.org) | MIT | Tests |
| [Coverage.py](https://github.com/coveragepy/coveragepy) | Apache-2.0 | Test coverage |
| [Ruff](https://docs.astral.sh/ruff) | MIT | Lint |
| [mypy](https://www.mypy-lang.org) | MIT | Type checks |
| [Import Linter](https://import-linter.readthedocs.io) | BSD-2-Clause | Enforcing the engine's layers |
| [TypeScript](https://www.typescriptlang.org) 5.9.3 | Apache-2.0 | Building the extension |
| [@types/node](https://www.npmjs.com/package/@types/node), [@types/vscode](https://www.npmjs.com/package/@types/vscode) | MIT | Type definitions |
| [@vscode/vsce](https://github.com/microsoft/vscode-vsce) 4.1.1 | MIT | Packaging the extension |
| [Playwright](https://playwright.dev) | Apache-2.0 | Checking the viewer in a browser during development |

## Platforms

- **GitHub Actions** runs the tests and publishes the demo site, using `actions/checkout`,
  `actions/setup-python`, `actions/setup-node`, `actions/configure-pages`,
  `actions/upload-pages-artifact` and `actions/deploy-pages` (all MIT).
- **GitHub Pages** hosts the demo site.
- **Visual Studio Marketplace** hosts the extension.
- **VS Code extension API** (MIT) is used by the extension.
