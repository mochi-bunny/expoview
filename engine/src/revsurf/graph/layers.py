"""Which layer of the software each file belongs to, such as Front end, API or Data.

Names are a weak guide, because people name folders and files as they like. So the guess rests on
what the code does, in this order:

1. A person's setting under `layers:` in .review/structure.yaml always wins.
2. Evidence in the code: the file type, and what it uses, such as a web server, SQL, the browser's
   page, a scheduler or an email library. This alone decides most files.
3. Words in the file's own code, such as `request` or `job`. Each adds a little.
4. Folder and file names add a little more.
5. The rest are placed by their links, one at a time: a file used only by front-end code is front
   end, and one used by the API that uses the data layer is logic.
6. Anything still unclear is Logic.

Classes and functions take their file's layer. Folders get none, because they can hold several.
"""

from __future__ import annotations

import re
from collections.abc import Callable, Iterable, Mapping
from dataclasses import dataclass
from pathlib import PurePosixPath

from revsurf.model.types import Edge, Node

FRONT_END = "Front end"
API = "API"
LOGIC = "Logic"
DATA = "Data"
JOBS = "Background jobs"
OPS = "Operations"

# The order lanes are shown in, from what users see to what keeps the system running.
LAYER_ORDER = (FRONT_END, API, LOGIC, DATA, JOBS, OPS)

LAYER_ABOUT = {
    FRONT_END: "What users see and click: pages, forms and browser code.",
    API: "Receives requests and sends answers: routes, handlers and the server.",
    LOGIC: "The business rules, such as prices, orders or loans.",
    DATA: "Stores and reads data: queries, models and database changes.",
    JOBS: "Work done in the background, such as queues and emails.",
    OPS: "Keeps the system running: scripts, backups and deployment.",
}

STRONG = 5  # one piece of evidence like this is enough
SURE = 4  # the score a layer needs, and its lead over the next, to be decided without links
_NOTHING = "no sign of pages, requests, data, jobs or scripts"

# fmt: off
_EXTENSIONS = {
    FRONT_END: {".html", ".htm", ".css", ".scss", ".sass", ".less", ".vue", ".svelte", ".jsx",
                ".tsx"},
    DATA: {".sql", ".prisma", ".graphql"},
    OPS: {".sh", ".bash", ".zsh", ".ps1", ".bat", ".cmd", ".tf", ".dockerfile"},
}

# What the code uses. Each is worth STRONG once, however often it appears.
_EVIDENCE: dict[str, tuple[tuple[str, re.Pattern[str]], ...]] = {
    API: (
        ("runs a web server", re.compile(
            r"\bhttp\.server\b|\b\w*HTTPRequestHandler\b|\bhttp\.createServer\b|"
            r"\bdef do_(GET|POST|PUT|PATCH|DELETE)\b|\.listen\(\s*\d+|"
            r"(\bimport|\bfrom|\brequire\()\s*['\"]?(flask|fastapi|django|starlette|aiohttp|"
            r"express|koa|fastify|@hapi|tornado|sanic)\b")),
        ("declares web routes", re.compile(
            r"@(app|router|api|bp|blueprint)\.(get|post|put|patch|delete|route)\b|"
            r"\b(app|router)\.(get|post|put|patch|delete)\(\s*['\"]/|"
            r"@(Get|Post|Put|Delete)Mapping\b|\bres\.(status|json|send)\(")),
    ),
    DATA: (
        ("contains SQL queries", re.compile(
            r"\b(SELECT\s+[\w*.,\s()]+?\s+FROM|INSERT\s+INTO|UPDATE\s+\w+\s+SET|"
            r"DELETE\s+FROM|CREATE\s+(TABLE|INDEX)|ALTER\s+TABLE)\b")),
        ("opens a database", re.compile(
            r"\b(sqlite3|psycopg2?|pymysql|mysql|pg|redis|pymongo|mongodb)\.(connect|Client|"
            r"MongoClient|createPool|Pool)\b|\bcreate_engine\(|\bnew\s+(PrismaClient|Pool|"
            r"MongoClient|Sequelize)\b|\bexecutescript\(|\bPRAGMA\b")),
        ("defines database models", re.compile(
            r"\bdeclarative_base\(|\bmodels\.Model\b|\bmongoose\.(Schema|model)\b|@Entity\b|"
            r"\bColumn\(\s*(Integer|String|Text)|\bTable\(\s*['\"]")),
    ),
    FRONT_END: (
        ("changes the web page", re.compile(
            r"\bdocument\.(getElementById|querySelector|querySelectorAll|createElement|body)\b|"
            r"\bwindow\.(location|addEventListener)\b|\.addEventListener\(|\.innerHTML\b|"
            r"\.textContent\s*=|\blocalStorage\b")),
        ("builds a user interface", re.compile(
            r"\buse(State|Effect|Ref|Memo)\(|\bclassName=|\bReactDOM\b|\bcreateApp\(|"
            r"@Component\(|\bdefineComponent\(")),
    ),
    JOBS: (
        ("runs scheduled or queued work", re.compile(
            r"(\bimport|\bfrom|\brequire\()\s*['\"]?(celery|apscheduler|bullmq|bull|sidekiq|"
            r"dramatiq|huey|rq|node-cron|agenda)\b|@(shared_task|periodic_task)\b|"
            r"\bschedule\.every\(|\bsetInterval\(")),
        ("sends email", re.compile(
            r"(\bimport|\bfrom|\brequire\()\s*['\"]?(smtplib|nodemailer|@sendgrid|sendgrid)\b|"
            r"\bsend_mail\(")),
    ),
    OPS: (
        ("is a shell script", re.compile(r"\A#!\s*/(usr/)?bin/(env\s+)?(ba|z)?sh\b")),
        ("runs deployment tools", re.compile(
            r"\b(docker|kubectl|terraform|ansible|helm)\b.{0,40}\b(run|apply|build|push|deploy)\b")),
    ),
}

# A call to someone else's web API. In browser code that makes it front end. Anywhere, it means
# words like "request" and "response" are about that other service, so they are not counted.
_CALLS_API = re.compile(
    r"\bfetch\(|\baxios\b|\bXMLHttpRequest\b|\bhttpx\.|\brequests\.(get|post|put|patch|"
    r"delete|Session)\b|\burllib\.request\b|\bClientSession\(|\b(anthropic|openai|genai)\."
)
_BROWSER_SUFFIXES = {".js", ".mjs", ".ts", ".jsx", ".tsx", ".vue", ".svelte"}

# Words that hint at a layer. Each different word adds 1, up to 3 per layer. There are none for
# Data: business code talks about saving things too, so only real database use counts.
_WORDS = {
    API: {"request", "response", "route", "routes", "router", "endpoint", "endpoints", "status",
          "http", "header", "headers", "cookie", "middleware", "401", "403", "404", "409"},
    FRONT_END: {"click", "button", "form", "element", "dom", "css", "display", "page", "submit",
                "screen", "component", "html"},
    JOBS: {"job", "jobs", "queue", "queued", "worker", "workers", "schedule", "scheduled", "cron",
           "email", "emails", "mail", "deliver", "retry", "due", "background"},
    OPS: {"deploy", "deployment", "backup", "backups", "restore", "docker", "container",
          "cluster", "provision", "rotate", "cleanup"},
}

_NAMES = {
    FRONT_END: {"frontend", "front-end", "front_end", "web", "ui", "client", "static", "public",
                "components", "pages", "templates", "assets", "www"},
    API: {"api", "apis", "routes", "router", "routers", "controllers", "controller", "handlers",
          "endpoints", "server", "http", "rest", "graphql", "views"},
    DATA: {"db", "database", "databases", "data", "models", "model", "repository",
           "repositories", "migrations", "dao", "schema", "schemas", "store", "storage",
           "persistence", "entities"},
    JOBS: {"worker", "workers", "jobs", "job", "tasks", "queue", "queues", "cron", "scheduler",
           "consumers", "background"},
    OPS: {"ops", "scripts", "deploy", "deployment", "infra", "infrastructure", "devops", "ci"},
    LOGIC: {"services", "service", "domain", "core", "logic", "business", "usecases"},
}

_IMPORT_LINE = re.compile(r"^\s*(import|from)\b.*$|\brequire\([^)]*\)", re.MULTILINE)
_ALIASES = re.compile(
    r"^\s*import\s+([\w.]+)(?:\s+as\s+(\w+))?|"           # import a.b [as c]
    r"^\s*from\s+[\w.]+\s+import\s+\(?([\w \t,]+)\)?|"    # from a import b, c as d
    r"^\s*import\s+\*\s+as\s+(\w+)|^\s*import\s+(\w+)\s+from",  # JS: * as ns, or a default
    re.MULTILINE,
)
# fmt: on


@dataclass(frozen=True)
class LayerGuess:
    layer: str
    reason: str
    # How sure the guess is: "high" (clear evidence in the code), "medium" (placed by its links or
    # several small signs), "low" (no sign, so Logic by default), or "set" (the layer map says so).
    confidence: str = "low"


@dataclass
class _Score:
    points: dict[str, int]
    reasons: dict[str, list[str]]

    def best(self) -> tuple[str, int, int]:
        """The top layer, its score, and how far it leads the next one."""
        ranked = sorted(self.points.items(), key=lambda kv: (-kv[1], LAYER_ORDER.index(kv[0])))
        if ranked[0][1] == 0:
            return LOGIC, 0, 0
        return ranked[0][0], ranked[0][1], ranked[0][1] - ranked[1][1]

    def why(self, layer: str) -> str:
        return "; ".join(self.reasons.get(layer, []))


def _words(source: str) -> set[str]:
    """Words from this file's own names and text, with camelCase and snake_case split.

    Imports, and names from other files such as `repository.insert_order` or `ApiError`, are left
    out: they describe the other file, not this one.
    """
    modules: set[str] = set()  # used as `module.thing`
    imported: set[str] = set()  # names that belong to another file, such as ApiError
    for m in _ALIASES.finditer(source):
        dotted, alias, listed, star, default = m.groups()
        if dotted:
            modules.add(alias or dotted.split(".")[0])
        for part in (listed or "").split(","):
            if part.strip():
                imported.add(part.split(" as ")[-1].strip())
        modules.update(n for n in (star, default) if n)
    own = _IMPORT_LINE.sub(" ", source)
    for name in modules | imported:
        own = re.sub(rf"\b{re.escape(name)}(\.\w+)?\b", " ", own)
    spaced = re.sub(r"([a-z0-9])([A-Z])", r"\1 \2", own)
    return {w.lower() for w in re.findall(r"[A-Za-z]+|\d{3}", spaced)}


def _score(path: str, source: str) -> _Score:
    points = dict.fromkeys(LAYER_ORDER, 0)
    reasons: dict[str, list[str]] = {}

    def add(layer: str, value: int, reason: str) -> None:
        points[layer] += value
        reasons.setdefault(layer, []).append(reason)

    pure = PurePosixPath(path)
    suffix = pure.suffix.lower() or (".dockerfile" if pure.name.lower() == "dockerfile" else "")
    for layer, suffixes in _EXTENSIONS.items():
        if suffix in suffixes:
            add(layer, STRONG * 2, f"{suffix} file")
    for layer, signs in _EVIDENCE.items():
        for why, pattern in signs:
            if pattern.search(source):
                add(layer, STRONG, f"the code {why}")
    client = points[API] == 0 and bool(_CALLS_API.search(source))
    if client and suffix in _BROWSER_SUFFIXES:
        add(FRONT_END, 3, "the code calls a web API")
    words = _words(source)
    for layer, vocabulary in _WORDS.items():
        if client and layer == API:
            continue
        found = sorted(words & vocabulary)
        if len(found) >= 2:
            add(layer, min(3, len(found)), f"words in the code: {', '.join(found[:4])}")
    named = [p.lower() for p in pure.parent.parts] + [pure.stem.lower()]
    for layer, names in _NAMES.items():
        hits = [n for n in named if n in names]
        if hits:
            add(layer, 1, f"named {hits[-1]}")
    return _Score(points, reasons)


def _override(path: str, overrides: Mapping[str, str]) -> LayerGuess | None:
    """The longest matching folder or file in structure.yaml wins."""
    best = ""
    for prefix in overrides:
        clean = prefix.strip("/")
        if (path == clean or path.startswith(f"{clean}/")) and len(clean) > len(best):
            best = clean
    if not best:
        return None
    return LayerGuess(str(overrides[best]), f"set in structure.yaml for {best}", "set")


def _own(score: _Score) -> LayerGuess:
    """A file's layer from its own signs alone, which takes at least three."""
    layer, points, _ = score.best()
    if points >= 3:
        return LayerGuess(layer, score.why(layer), "medium")
    return LayerGuess(LOGIC, _NOTHING, "low")


def guess_layer(
    path: str, source: str = "", overrides: Mapping[str, str] | None = None
) -> LayerGuess:
    """One file's layer from its own content alone, without looking at its links."""
    if overrides and (found := _override(path, overrides)):
        return found
    return _own(_score(path, source))


def _layer_names(layers: set[str]) -> str:
    ordered = [name for name in LAYER_ORDER if name in layers]
    return " and ".join(ordered) + (" layers" if len(ordered) > 1 else " layer")


def _linked(layer: str, reason: str) -> LayerGuess:
    return LayerGuess(layer, reason, "medium")


def _by_links(
    file_id: str,
    score: _Score,
    decided: Mapping[str, str],
    users: Mapping[str, set[str]],
    uses: Mapping[str, set[str]],
) -> LayerGuess | None:
    """Place a file by the decided files around it, or None if they do not settle it."""
    used_by = {decided[f] for f in users.get(file_id, ()) if f in decided}
    using = {decided[f] for f in uses.get(file_id, ()) if f in decided}
    # Code used only by the data layer is often the caller's own helper, such as a job runner
    # that also saves its progress, so Data is not passed on to it.
    own, points, _ = score.best()
    weak = points >= 2
    if weak and own in used_by:
        return _linked(own, f"{score.why(own)}; used by the {own} layer")
    if DATA in using and used_by and used_by <= {API, FRONT_END, JOBS, LOGIC}:
        return _linked(LOGIC, f"used by the {_layer_names(used_by)}, and uses the Data layer")
    # Only a starting point, which nothing uses, takes its layer from what it uses. Business code
    # that raises the API's errors is still business code.
    if not users.get(file_id) and points >= 3 and own in using:
        return _linked(own, f"{score.why(own)}; uses the {own} layer")
    if len(used_by) == 1 and DATA not in used_by:
        (only,) = used_by
        return _linked(only, f"used only by the {only} layer")
    if not users.get(file_id) and len(using) == 1 and not using & {LOGIC, DATA}:
        (only,) = using
        return _linked(only, f"starts work in the {only} layer, and nothing uses it")
    if used_by and used_by <= {LOGIC, API, JOBS}:
        return _linked(LOGIC, f"used by the {_layer_names(used_by)}")
    return None


def assign_layers(
    nodes: Iterable[Node],
    read_source: Callable[[str], str],
    overrides: Mapping[str, str] | None = None,
    edges: Iterable[Edge] = (),
) -> dict[str, LayerGuess]:
    """Layer of every file, class and function, by node id. Folders are left out."""
    nodes = list(nodes)
    # A package with files below it is shown as a folder, even when its __init__ has code.
    parents = {n.parent_id for n in nodes if n.kind == "module"}
    file_nodes = {
        n.node_id: n
        for n in nodes
        if n.kind == "module" and not n.is_folder and n.node_id not in parents
    }

    def file_of(node_id: str) -> str | None:
        module = node_id.split(":", 1)[0]
        while module and module not in file_nodes:
            module = module.rpartition(".")[0]
        return module or None

    users: dict[str, set[str]] = {}
    uses: dict[str, set[str]] = {}
    for e in edges:
        a, b = file_of(e.src_id), file_of(e.dst_id)
        if e.kind in ("calls", "imports") and a and b and a != b:
            uses.setdefault(a, set()).add(b)
            users.setdefault(b, set()).add(a)

    files: dict[str, LayerGuess] = {}
    firm: set[str] = set()  # decided on good evidence, so it may place the files around it
    unsure: dict[str, _Score] = {}
    for file_id, n in file_nodes.items():
        if overrides and (found := _override(n.path, overrides)):
            files[file_id] = found
            firm.add(file_id)
            continue
        score = _score(n.path, read_source(n.path))
        layer, points, lead = score.best()
        if points >= SURE and lead >= 2:
            files[file_id] = LayerGuess(layer, score.why(layer), "high")
            firm.add(file_id)
        else:
            unsure[file_id] = score

    # Settle unclear files one at a time, starting with the one whose neighbours are best known,
    # so each decision can use the ones before it. When links settle nothing, the file with the
    # most evidence of its own is decided from that, and links take over again.
    def known(f: str) -> float:
        around = users.get(f, set()) | uses.get(f, set())
        return sum(n in firm for n in around) / len(around) if around else 0.0

    while unsure:
        decided = {f: g.layer for f, g in files.items() if f in firm}
        order = sorted(unsure, key=lambda f: (-known(f), -unsure[f].best()[1], f))
        pick = None
        for f in order:
            if known(f) > 0 and (guess := _by_links(f, unsure[f], decided, users, uses)):
                pick = (f, guess)
                break
        if pick is not None:
            firm.add(pick[0])  # placed by firm neighbours
        else:
            f = min(unsure, key=lambda f: (-unsure[f].best()[1], f))
            pick = (f, _own(unsure[f]))
            if unsure[f].best()[1] >= 3:  # several signs of its own
                firm.add(f)
        files[pick[0]] = pick[1]
        del unsure[pick[0]]

    out = dict(files)
    for n in nodes:
        if n.kind != "module" and (owner := file_of(n.node_id)):
            out[n.node_id] = files[owner]
    return out


def ordered_layers(names: Iterable[str]) -> list[str]:
    """Known layers in their usual order, then any a person named, alphabetically."""
    present = set(names)
    known = [name for name in LAYER_ORDER if name in present]
    return known + sorted(present - set(LAYER_ORDER))


# ---------- The layer map: saved guesses that a person approves ----------


def map_entry_for(path: str, entries: Iterable[str]) -> str | None:
    """The folder or file entry that covers this path: the longest match wins."""
    best = None
    for prefix in entries:
        clean = prefix.strip("/")
        if (path == clean or path.startswith(f"{clean}/")) and len(clean) > len(best or ""):
            best = clean
    return best


@dataclass(frozen=True)
class LayerProposal:
    path: str  # a folder, or a file when its folder holds several layers
    layer: str
    confidence: str  # the least sure of its files
    evidence: str
    files: int


_CONFIDENCE_RANK = {"low": 0, "medium": 1, "high": 2, "set": 3}


def propose_layer_map(
    files: Mapping[str, LayerGuess], taken: Iterable[str] = ()
) -> list[LayerProposal]:
    """Group file guesses, keyed by path, into as few folder entries as stay true.

    A folder whose files all share a layer becomes one entry. A folder that mixes layers is split
    into its subfolders, and its own files get an entry each. A folder that holds an approved
    entry (`taken`) is split too, so a proposal never claims a part a person already placed.
    """
    paths = sorted(files)
    taken = [t.strip("/") for t in taken]
    out: list[LayerProposal] = []

    def under(folder: str) -> list[str]:
        return [p for p in paths if not folder or p.startswith(f"{folder}/")]

    def entry(path: str, members: list[str]) -> LayerProposal:
        layer = files[members[0]].layer
        confidence = min((files[m].confidence for m in members), key=_CONFIDENCE_RANK.__getitem__)
        if len(members) == 1:
            evidence = files[members[0]].reason
        else:
            reasons: dict[str, int] = {}
            words: set[str] = set()
            for m in members:
                for part in files[m].reason.split("; "):
                    if part.startswith("words in the code: "):
                        words.update(part.removeprefix("words in the code: ").split(", "))
                        continue
                    reasons[part] = reasons.get(part, 0) + 1
            if words:  # one line for all of them, not one per file
                reasons["words in the code: " + ", ".join(sorted(words)[:5])] = 1

            # Evidence from the code first; names, links and "no sign" only fill in.
            def weak(k: str) -> int:
                return 2 if k == _NOTHING else int(k.startswith(("named ", "used ", "starts ")))

            top = sorted(reasons, key=lambda k: (weak(k), -reasons[k], k))[:2]
            evidence = f"{len(members)} files: " + "; ".join(top)
        return LayerProposal(path, layer, confidence, evidence, len(members))

    def walk(folder: str) -> None:
        members = under(folder)
        holds_taken = any(t.startswith(f"{folder}/") for t in taken)
        if folder and not holds_taken and len({files[m].layer for m in members}) == 1:
            out.append(entry(folder, members))
            return
        depth = len(PurePosixPath(folder).parts) if folder else 0
        subfolders = sorted(
            {"/".join(PurePosixPath(m).parts[: depth + 1]) for m in members} - set(members)
        )
        for sub in subfolders:
            walk(sub)
        for m in members:
            if len(PurePosixPath(m).parts) == depth + 1:
                out.append(entry(m, [m]))

    walk("")
    return sorted(out, key=lambda e: e.path)


@dataclass(frozen=True)
class LayerRule:
    src: str  # the layer that must not use...
    dst: str  # ...this one
    clause_id: str
    reason: str


# Used when structure.yaml has no `layer_rules:`. Each says which layer must not call which.
DEFAULT_LAYER_RULES = (
    LayerRule(FRONT_END, DATA, "L-RULE-01", "Pages must reach the data through the API"),
    LayerRule(DATA, FRONT_END, "L-RULE-02", "The data layer must not call the pages"),
    LayerRule(DATA, API, "L-RULE-02", "The data layer must not call the API"),
    LayerRule(LOGIC, FRONT_END, "L-RULE-03", "Business rules must not depend on the pages"),
    LayerRule(LOGIC, API, "L-RULE-03", "Business rules must not depend on the API"),
)


@dataclass(frozen=True)
class LayerBreak:
    src: str
    dst: str
    src_layer: str
    dst_layer: str
    clause_id: str
    reason: str


def find_layer_breaks(
    layer_of: Mapping[str, str], edges: Iterable[Edge], rules: Iterable[LayerRule]
) -> list[LayerBreak]:
    """Calls and imports between layers that a rule forbids, one per pair of nodes."""
    by_pair = {(r.src, r.dst): r for r in rules}
    found: dict[tuple[str, str, str], LayerBreak] = {}
    for e in edges:
        if e.kind not in ("calls", "imports"):
            continue
        a, b = layer_of.get(e.src_id), layer_of.get(e.dst_id)
        if a and b and a != b and (rule := by_pair.get((a, b))):
            key = (e.src_id, e.dst_id, rule.clause_id)
            found.setdefault(key, LayerBreak(e.src_id, e.dst_id, a, b, rule.clause_id, rule.reason))
    return sorted(found.values(), key=lambda x: (x.clause_id, x.src, x.dst))
