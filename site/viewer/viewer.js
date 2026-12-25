// The Review Surface — zero-CDN static graph viewer.
// Key invariant: lay out ONCE, then toggle overlays by node id with NO re-layout.

const BADGES = {
  needs_correction: "!",
  unverified: "?",
  contested: "C",
  created: "A",
  edited: "M",
  deleted: "D",
  renamed: "R",
  stale: "S",
  accepted: "✓",
};

const STATE_CSS = {
  needs_correction: { stroke: "var(--rs-needs-correction)", fill: "var(--rs-needs-bg)" },
  unverified: { stroke: "var(--rs-unverified)", fill: "var(--rs-unverified-bg)" },
  contested: { stroke: "var(--rs-contested)", fill: "var(--rs-contested-bg)" },
  created: { stroke: "var(--rs-created)", fill: "var(--rs-created-bg)" },
  edited: { stroke: "var(--rs-edited)", fill: "var(--rs-edited-bg)" },
  stale: { stroke: "var(--rs-stale)", fill: "var(--rs-stale-bg)" },
  accepted: { stroke: "var(--rs-accepted)", fill: "var(--rs-accepted-bg)" },
};

const STATE_LABEL = {
  needs_correction: "Needs correction",
  unverified: "Unverified",
  contested: "Contested",
  created: "New",
  edited: "Edited",
  deleted: "Deleted",
  renamed: "Renamed",
  stale: "Stale",
  accepted: "Accepted",
};

const REASON_LABEL = {
  diverges: "Differs from design",
  acceptance_failing: "Acceptance test failing",
  developer_failing: "Developer test failing",
  layer_violation: "Layer violation",
  near_duplicate: "Near-duplicate",
  developer_tests_only: "Developer tests only",
  no_eval_coverage: "No tests",
  unaccepted: "Not accepted yet",
};

const state = {
  dataBase: "../data",
  run: null,
  graph: null,
  rootNodes: new Map(), // every node in the project, by id
  nodeIndex: {},
  layout: { pos: new Map(), titles: [] }, // computed once per scope; overlays never move it
  overlaysRegistry: [],
  activeOverlays: [],
  overlayData: new Map(),
  selectedNodeId: null,
  agents: [],
};

function safeFilename(nodeId) {
  return nodeId.replaceAll("/", "_").replaceAll(":", "__");
}

async function fetchJson(relPath) {
  const res = await fetch(`${state.dataBase}/${relPath}`);
  if (!res.ok) throw new Error(`Failed to fetch ${relPath}: ${res.status}`);
  return res.json();
}

const packageOf = (id) => id.split(":")[0].split(".")[0];
const moduleOf = (id) => id.split(":")[0];
const isInside = (id, scope) =>
  id === scope || id.startsWith(`${scope}.`) || id.startsWith(`${scope}:`);
const byId = (a, b) => a.id.localeCompare(b.id);

// ---------- Main graph: packages are columns, modules are cards, functions sit inside ----------

const CARD_W = 220;
const COL_GAP = 130;
const HEADER_H = 32;
const FN_H = 28;
const FN_GAP = 10;
const PAD = 12;

function computeStableLayout(graph) {
  const pos = new Map();
  const titles = [];
  const modules = graph.nodes.filter((n) => n.kind === "module").sort(byId);
  const packages = [...new Set(graph.nodes.map((n) => packageOf(n.id)))].sort();

  packages.forEach((pkg, col) => {
    const x = 30 + col * (CARD_W + COL_GAP);
    let y = 58;
    titles.push({ id: pkg, x, y: 18 });
    for (const mod of modules.filter((m) => packageOf(m.id) === pkg)) {
      const parts = graph.nodes
        .filter((n) => n.kind !== "module" && moduleOf(n.id) === mod.id)
        .sort(byId);
      if (mod.id === pkg && !parts.length) continue; // the column title stands for the package
      const h = HEADER_H + (parts.length ? parts.length * (FN_H + FN_GAP) + PAD - FN_GAP : 0);
      pos.set(mod.id, { x, y, w: CARD_W, h, header: true });
      parts.forEach((n, i) => {
        pos.set(n.id, {
          x: x + PAD,
          y: y + HEADER_H + i * (FN_H + FN_GAP),
          w: CARD_W - 2 * PAD,
          h: FN_H,
        });
      });
      y += h + 22;
    }
  });
  return { pos, titles };
}

// Imports repeat what calls already show, so keep only those with no call between the modules.
// "from ledger import post" also records an import of `ledger`; keep only the specific one.
function visibleEdges(graph, forced = new Set()) {
  const called = new Set(
    graph.edges.filter((e) => e.kind === "calls").map((e) => `${moduleOf(e.src)}->${moduleOf(e.dst)}`)
  );
  return graph.edges.filter((e) => {
    if (e.kind === "contains") return false;
    if (e.kind !== "imports" || forced.has(`${e.src}->${e.dst}`)) return true;
    return (
      !called.has(`${e.src}->${e.dst}`) &&
      !graph.edges.some((o) => o.src === e.src && o.dst !== e.dst && isInside(o.dst, e.dst))
    );
  });
}

function edgePath(a, b) {
  const ay = a.y + (a.header ? HEADER_H : a.h) / 2;
  const by = b.y + (b.header ? HEADER_H : b.h) / 2;
  if (Math.abs(a.x - b.x) < CARD_W) {
    // Same column: bow out to the right so the line never crosses a card.
    const ax = a.x + a.w;
    const bx = b.x + b.w;
    const out = Math.max(ax, bx) + Math.min(70, 24 + Math.abs(by - ay) * 0.12);
    return `M ${ax} ${ay} C ${out} ${ay}, ${out} ${by}, ${bx + 3} ${by}`;
  }
  const right = b.x > a.x;
  const ax = right ? a.x + a.w : a.x;
  const bx = right ? b.x - 3 : b.x + b.w + 3;
  const mid = (ax + bx) / 2;
  return `M ${ax} ${ay} C ${mid} ${ay}, ${mid} ${by}, ${bx} ${by}`;
}

function arrowDefs(prefix) {
  const defs = svgEl("defs");
  for (const [name, color] of [
    ["base", "var(--rs-muted)"],
    ["focus", "var(--rs-stale)"],
    ["alert", "var(--rs-needs-correction)"],
  ]) {
    const marker = svgEl("marker", {
      id: `${prefix}-${name}`,
      viewBox: "0 0 10 10",
      refX: 8,
      refY: 5,
      markerWidth: 7,
      markerHeight: 7,
      markerUnits: "userSpaceOnUse",
      orient: "auto-start-reverse",
    });
    marker.append(svgEl("path", { d: "M 0 0 L 10 5 L 0 10 z", fill: color }));
    defs.append(marker);
  }
  return defs;
}

function clip(text, max) {
  return text.length > max ? `${text.slice(0, max - 1)}…` : text;
}

function makeClickable(el, nodeId, label) {
  el.setAttribute("tabindex", "0");
  el.setAttribute("role", "button");
  el.setAttribute("aria-label", label);
  el.classList.add("clickable");
  el.onclick = () => selectNode(nodeId);
  el.onkeydown = (ev) => {
    if (ev.key === "Enter" || ev.key === " ") {
      ev.preventDefault();
      selectNode(nodeId);
    }
  };
  const title = svgEl("title");
  title.textContent = label;
  el.append(title);
}

function overlayValues(name) {
  return state.activeOverlays.includes(name) ? state.overlayData.get(name)?.values || {} : null;
}

function overlayEdges(name) {
  return state.activeOverlays.includes(name) ? state.overlayData.get(name)?.edges || [] : [];
}

function renderGraph() {
  const svg = document.getElementById("graph-svg");
  svg.innerHTML = "";
  const { pos, titles } = state.layout;
  const sel = state.selectedNodeId;

  let maxX = 0;
  let maxY = 0;
  for (const p of pos.values()) {
    maxX = Math.max(maxX, p.x + p.w + 80);
    maxY = Math.max(maxY, p.y + p.h + 24);
  }
  svg.setAttribute("viewBox", `0 0 ${maxX} ${maxY}`);
  svg.setAttribute("width", maxX);
  svg.setAttribute("height", maxY);
  svg.append(arrowDefs("arrow"));

  const complexity = overlayValues("complexity");
  const coupling = overlayValues("coupling");
  const cohesion = overlayValues("cohesion");
  const hotspots = overlayValues("hotspots");
  const coverage = overlayValues("coverage");
  const cycles = new Set(overlayEdges("cycles").map((e) => `${e.src}->${e.dst}`));
  const layers = new Set(overlayEdges("layers").map((e) => `${e.src}->${e.dst}`));

  for (const t of titles) {
    const node = state.rootNodes.get(t.id);
    const g = svgEl("g");
    const text = svgEl("text", { x: t.x, y: t.y + 16, class: "pkg-title" });
    text.textContent = t.id;
    g.append(text);
    if (sel === t.id) {
      g.append(
        svgEl("line", { x1: t.x, y1: t.y + 24, x2: t.x + CARD_W, y2: t.y + 24, class: "pkg-line" })
      );
    }
    if (node) makeClickable(g, t.id, `Package ${t.id}: ${STATE_LABEL[node.state]}`);
    svg.append(g);
  }

  const cards = svgEl("g");
  const lines = svgEl("g");
  const boxes = svgEl("g");
  svg.append(cards, lines, boxes);

  for (const n of state.graph.nodes) {
    const p = pos.get(n.id);
    if (!p) continue;
    const css = STATE_CSS[n.state] || STATE_CSS.unverified;
    const isModule = n.kind === "module";
    const g = svgEl("g", { class: n.external ? "external" : "" });
    // One visual channel per overlay; positions never change.
    const grow = complexity && !isModule ? Math.min(8, Number(complexity[n.id] || 1) * 1.2) : 0;
    const width = coupling ? Math.min(5, 1 + Number(coupling[n.id] || 0) * 0.6) : 1.2;
    const rect = {
      x: p.x - grow / 2,
      y: p.y - grow / 2,
      width: p.w + grow,
      height: p.h + grow,
      rx: isModule ? 10 : 6,
    };
    if (hotspots && Number(hotspots[n.id] || 0) >= 6) {
      g.append(
        svgEl("rect", {
          x: rect.x - 4,
          y: rect.y - 4,
          width: rect.width + 8,
          height: rect.height + 8,
          rx: 12,
          class: "halo",
        })
      );
    }
    g.append(
      svgEl("rect", {
        ...rect,
        fill: isModule ? "var(--rs-surface)" : css.fill,
        "fill-opacity": cohesion ? Math.max(0.25, Number(cohesion[n.id] ?? 1)) : 1,
        stroke: sel === n.id ? "var(--rs-stale)" : isModule ? "var(--rs-border)" : css.stroke,
        "stroke-width": sel === n.id ? width + 1.4 : width,
      })
    );
    const midY = p.y + (isModule ? HEADER_H : p.h) / 2 + 4;
    const label = svgEl("text", { x: p.x + 10, y: midY, class: isModule ? "mod-label" : "fn-label" });
    label.textContent = clip(n.label, isModule ? 24 : 22);
    const metrics = [];
    if (complexity && !isModule) metrics.push(`cc ${complexity[n.id] ?? 1}`);
    if (coverage && !isModule) metrics.push(`${Math.round(Number(coverage[n.id] || 0) * 100)}%`);
    const badge = svgEl("text", {
      x: p.x + p.w - 10,
      y: midY,
      "text-anchor": "end",
      fill: css.stroke,
      class: "node-badge",
    });
    badge.textContent = [...metrics, BADGES[n.state] || "?"].join("  ");
    g.append(label, badge);
    makeClickable(g, n.id, `${n.id}: ${STATE_LABEL[n.state] || n.state}`);
    (isModule ? cards : boxes).append(g);
  }

  const touchesSelection = (e) => sel && (isInside(e.src, sel) || isInside(e.dst, sel));
  const anySelected = state.graph.edges.some((e) => e.kind !== "contains" && touchesSelection(e));
  for (const e of visibleEdges(state.graph, new Set([...cycles, ...layers]))) {
    const a = pos.get(e.src);
    const b = pos.get(e.dst);
    if (!a || !b) continue;
    const key = `${e.src}->${e.dst}`;
    const alert = cycles.has(key) || layers.has(key);
    const kind = alert ? "alert" : touchesSelection(e) ? "focus" : "base";
    lines.append(
      svgEl("path", {
        d: edgePath(a, b),
        class: `edge ${kind}${kind === "base" && anySelected ? " dim" : ""}`,
        "stroke-dasharray": layers.has(key) ? "6 4" : e.kind === "imports" ? "3 3" : "none",
        "marker-end": `url(#arrow-${kind})`,
      })
    );
  }
  for (const d of overlayEdges("duplicates")) {
    const a = pos.get(d.src);
    const b = pos.get(d.dst);
    if (a && b) lines.append(svgEl("path", { d: edgePath(a, b), class: "edge duplicate" }));
  }
}

// ---------- Outline ----------

function renderOutline() {
  const list = document.getElementById("outline-list");
  list.innerHTML = "";
  for (const n of state.graph.nodes.filter((x) => !x.external).sort(byId)) {
    const depth = n.id.split(/[.:]/).length - 1;
    const item = document.createElement("button");
    item.type = "button";
    item.className = `outline-item ${n.kind}${state.selectedNodeId === n.id ? " active" : ""}`;
    item.style.paddingLeft = `${8 + depth * 14}px`;
    item.title = `${n.id}: ${STATE_LABEL[n.state] || n.state}`;
    const label = document.createElement("span");
    label.className = "outline-label";
    label.textContent = n.label;
    const badge = document.createElement("span");
    badge.className = `badge ${n.state}`;
    badge.textContent = BADGES[n.state] || "?";
    item.append(label, badge);
    item.onclick = () => selectNode(n.id);
    list.append(item);
  }
}

function renderOverlayToggles() {
  const box = document.getElementById("overlay-toggles");
  box.innerHTML = "";
  for (const ov of state.overlaysRegistry) {
    const chip = document.createElement("button");
    chip.type = "button";
    const isActive = state.activeOverlays.includes(ov.name);
    chip.className = `overlay-chip${isActive ? " active" : ""}`;
    chip.textContent = ov.label;
    chip.title = `${ov.principle} · channel: ${ov.channel}`;
    chip.onclick = () => toggleOverlay(ov.name);
    box.append(chip);
  }
}

async function toggleOverlay(name) {
  const idx = state.activeOverlays.indexOf(name);
  if (idx >= 0) {
    state.activeOverlays.splice(idx, 1);
  } else {
    if (state.activeOverlays.length >= 2) {
      state.activeOverlays.shift();
    }
    state.activeOverlays.push(name);
    const data = await fetchJson(`overlays/${name}/root.json`);
    state.overlayData.set(name, data);
  }
  renderOverlayToggles();
  renderGraph(); // uses existing state.positions — zero re-layout
}

function svgEl(tag, attrs = {}) {
  const el = document.createElementNS("http://www.w3.org/2000/svg", tag);
  for (const [k, v] of Object.entries(attrs)) el.setAttribute(k, String(v));
  return el;
}

// ---------- Inspector: connections diagram for packages, modules and classes ----------

const CHIP_W = 166;
const CHIP_H = 30;
const CHIP_GAP_X = 14;
const CHIP_GAP_Y = 22;
const DIAGRAM_W = 2 * CHIP_W + CHIP_GAP_X + 24;

function connectionsModel(scope, graph) {
  const nodes = new Map(graph.nodes.map((n) => [n.id, n]));
  const isPackage = [...nodes.values()].some(
    (n) => n.kind === "module" && n.id !== scope && isInside(n.id, scope)
  );
  let edges;
  if (isPackage) {
    // A package diagram works at module level.
    const pairs = new Map();
    for (const e of visibleEdges(graph)) {
      const src = moduleOf(e.src);
      const dst = moduleOf(e.dst);
      if (src !== dst && nodes.has(src) && nodes.has(dst)) pairs.set(`${src}->${dst}`, { src, dst });
    }
    edges = [...pairs.values()];
  } else {
    edges = visibleEdges(graph).map((e) => ({ src: e.src, dst: e.dst, kind: e.kind }));
  }
  const inside = [...nodes.values()]
    .filter((n) => n.id !== scope && isInside(n.id, scope) && (!isPackage || n.kind === "module"))
    .sort(byId);
  const used = new Set();
  const users = new Set();
  for (const e of edges) {
    const srcIn = isInside(e.src, scope);
    const dstIn = isInside(e.dst, scope);
    if (srcIn && !dstIn) used.add(e.dst);
    if (!srcIn && dstIn) users.add(e.src);
  }
  // Parts used from above go on the top row and parts linked to below go last, so lines stay short.
  const links = (id, others) =>
    edges.some((e) => (e.src === id && others.has(e.dst)) || (e.dst === id && others.has(e.src)));
  const usersOnly = new Set([...users].filter((id) => !used.has(id)));
  const rank = (n) => (links(n.id, used) ? 1 : 0) - (links(n.id, usersOnly) ? 1 : 0);
  inside.sort((a, b) => rank(a) - rank(b) || byId(a, b));
  const pick = (ids) => [...ids].sort().map((id) => nodes.get(id)).filter(Boolean);
  return {
    users: pick(usersOnly),
    inside,
    used: pick(used),
    edges,
  };
}

function renderConnections(host, scope, graph) {
  const model = connectionsModel(scope, graph);
  if (!model.inside.length && !model.users.length && !model.used.length) return false;

  const svg = svgEl("svg", { class: "connections", role: "group", "aria-label": `Connections of ${scope}` });
  svg.append(arrowDefs("mini"));
  const back = svgEl("g");
  const lines = svgEl("g");
  const chips = svgEl("g");
  svg.append(back, lines, chips);
  const pos = new Map();
  let y = 0;

  const band = (title, items, framed) => {
    if (!items.length) return;
    const caption = svgEl("text", { x: 0, y: y + 11, class: "band-title" });
    caption.textContent = title;
    chips.append(caption);
    const top = y + 20;
    const rows = Math.ceil(items.length / 2);
    const inset = framed ? 12 : 0;
    const height = rows * CHIP_H + (rows - 1) * CHIP_GAP_Y;
    if (framed) {
      const frame = { x: 0, y: top, w: DIAGRAM_W, h: height + 2 * inset };
      back.append(
        svgEl("rect", { x: 1, y: top, width: frame.w - 2, height: frame.h, rx: 8, class: "frame" })
      );
      pos.set(scope, frame);
    }
    items.forEach((n, i) => {
      const alone = i === items.length - 1 && items.length % 2 === 1;
      const x = alone ? (DIAGRAM_W - CHIP_W) / 2 : 12 + (i % 2) * (CHIP_W + CHIP_GAP_X);
      const cy = top + inset + Math.floor(i / 2) * (CHIP_H + CHIP_GAP_Y);
      pos.set(n.id, { x, y: cy, w: CHIP_W, h: CHIP_H });
      const css = STATE_CSS[n.state] || STATE_CSS.unverified;
      const g = svgEl("g");
      g.append(
        svgEl("rect", {
          x, y: cy, width: CHIP_W, height: CHIP_H, rx: 6,
          fill: css.fill, stroke: css.stroke, "stroke-width": 1.2,
          "stroke-dasharray": framed ? "none" : "4 3",
        })
      );
      const name = framed ? n.label : n.kind === "module" ? n.id : n.id.split(".").slice(1).join(".").replace(":", ".") || n.id;
      const label = svgEl("text", { x: x + 9, y: cy + 19, class: "fn-label" });
      label.textContent = clip(name, 20);
      const badge = svgEl("text", {
        x: x + CHIP_W - 9, y: cy + 19, "text-anchor": "end", fill: css.stroke, class: "node-badge",
      });
      badge.textContent = BADGES[n.state] || "?";
      g.append(label, badge);
      makeClickable(g, n.id, `${n.id}: ${STATE_LABEL[n.state] || n.state}`);
      chips.append(g);
    });
    y = top + height + 2 * inset + 26;
  };
  band("USED BY", model.users, false);
  band("INSIDE", model.inside, true);
  band("USES", model.used, false);

  const pairs = new Set(model.edges.map((e) => `${e.src}->${e.dst}`));
  for (const e of model.edges) {
    const a = pos.get(e.src);
    const b = pos.get(e.dst);
    if (!a || !b) continue;
    const mutual = pairs.has(`${e.dst}->${e.src}`);
    if (mutual && e.src > e.dst) continue; // drawn once, with an arrow at both ends
    let d;
    if (Math.abs(a.y - b.y) < 2) {
      const right = b.x > a.x;
      d = `M ${right ? a.x + a.w : a.x} ${a.y + a.h / 2} L ${right ? b.x - 2 : b.x + b.w + 2} ${b.y + b.h / 2}`;
    } else {
      const down = b.y > a.y;
      const ax = a.x + a.w / 2;
      const bx = b.x + b.w / 2;
      const ay = down ? a.y + a.h : a.y;
      const by = down ? b.y - 2 : b.y + b.h + 2;
      const bend = (by - ay) / 2;
      d = `M ${ax} ${ay} C ${ax} ${ay + bend}, ${bx} ${by - bend}, ${bx} ${by}`;
    }
    const kind = mutual ? "alert" : "base";
    const path = svgEl("path", { d, class: `edge ${kind}`, "marker-end": `url(#mini-${kind})` });
    if (mutual) path.setAttribute("marker-start", `url(#mini-${kind})`);
    if (e.kind === "imports") path.setAttribute("stroke-dasharray", "3 3");
    lines.append(path);
  }
  svg.setAttribute("viewBox", `0 0 ${DIAGRAM_W} ${y - 18}`);
  host.append(svg);
  if (model.edges.some((e) => pairs.has(`${e.dst}->${e.src}`))) {
    const note = document.createElement("div");
    note.className = "meta";
    note.textContent = "Red double arrow: the two depend on each other.";
    host.append(note);
  }
  return true;
}

// ---------- Inspector ----------

function escapeHtml(text) {
  return String(text).replace(
    /[&<>"']/g,
    (c) => ({ "&": "&amp;", "<": "&lt;", ">": "&gt;", '"': "&quot;", "'": "&#39;" })[c]
  );
}

const PSEUDO_KEYWORDS =
  /^(IF|ELSE IF|ELSE|FOR|WHILE|REPEAT|TRY|ON ERROR|RETURN|RAISE|DEFINE|USES|CALL|SET)\b/;

// Blind summaries are one sentence on the first line, then pseudocode. Older ones are prose only.
function renderSummary(text) {
  const [sentence, ...rest] = text.trim().split("\n");
  const pseudo = rest.join("\n").replace(/^```.*$/gm, "").replace(/^\n+|\s+$/g, "");
  // One block per line with a hanging indent, so wrapped lines keep their nesting.
  const code = pseudo
    .split("\n")
    .filter((line) => line.trim())
    .map((line) => {
      const indent = line.length - line.trimStart().length;
      const html = escapeHtml(line.trim()).replace(PSEUDO_KEYWORDS, "<b>$1</b>");
      const block = line.startsWith("DEFINE ") ? ' class="block"' : "";
      return `<div${block} style="padding-left:${indent + 2}ch">${html}</div>`;
    })
    .join("");
  return (
    `<div>${escapeHtml(sentence)}</div>` + (code ? `<div class="pseudocode">${code}</div>` : "")
  );
}

function testsHtml(coverage) {
  const row = (label, c) => {
    const total = c.passing + c.failing;
    const result = !total
      ? '<span class="muted">none</span>'
      : c.failing
        ? `<span class="bad">${c.failing} of ${total} failing</span>`
        : `<span class="good">${total} passing</span>`;
    return `<div class="row"><span>${label}</span>${result}</div>`;
  };
  return row("Acceptance (from design)", coverage.acceptance) + row("Developer", coverage.developer);
}

function rolledUpHtml(detail) {
  if (detail.kind === "function" || (detail.reasons || []).length) return "";
  const causes = [...state.rootNodes.values()].filter(
    (n) => n.id !== detail.id && isInside(n.id, detail.id) && n.state === detail.state
  );
  const own = causes.filter((n) => !causes.some((c) => c.id !== n.id && isInside(c.id, n.id)));
  if (!own.length) return "";
  const links = own
    .map((n) => `<button type="button" class="link" data-node="${escapeHtml(n.id)}">${escapeHtml(n.label)}</button>`)
    .join(", ");
  return `<div class="rolled">Because of ${links}</div>`;
}

async function selectNode(nodeId) {
  state.selectedNodeId = nodeId;
  renderOutline();
  renderGraph();

  const pane = document.getElementById("inspector-content");
  const known = state.rootNodes.get(nodeId);
  const isContainer = known && known.kind !== "function";
  const [detail, scopeGraph] = await Promise.all([
    fetchJson(state.nodeIndex[nodeId] || `nodes/${safeFilename(nodeId)}.json`),
    isContainer ? fetchJson(`graph/${safeFilename(nodeId)}.json`).catch(() => null) : null,
  ]);
  if (state.selectedNodeId !== nodeId) return; // a newer click won

  const reasons = detail.reasons || [];
  const diverges = reasons.some((r) => r.kind === "diverges");
  const isPackage = [...state.rootNodes.values()].some(
    (n) => n.kind === "module" && n.parent === detail.id
  );
  const cov = {
    acceptance: detail.coverage?.acceptance || { passing: 0, failing: 0 },
    developer: detail.coverage?.developer || { passing: 0, failing: 0 },
  };
  const findings = reasons
    .map((r) => {
      const label = REASON_LABEL[r.kind] || r.kind.replaceAll("_", " ");
      const parts = r.kind === "diverges" ? r.detail.split("; ") : [r.detail];
      const clause = r.clause_id ? ` <code>${escapeHtml(r.clause_id)}</code>` : "";
      return `<li><strong>${escapeHtml(label)}</strong>${clause}${parts
        .map((p) => `<div>${escapeHtml(p)}</div>`)
        .join("")}</li>`;
    })
    .join("");
  const ratified = detail.ought?.ratified_by?.length
    ? `<div class="meta">${escapeHtml(detail.ought.design_version)} · approved by ${escapeHtml(
        detail.ought.ratified_by.join(", ")
      )}</div>`
    : "";
  const traces = state.agents
    .filter((a) => a.task_node_id === nodeId)
    .map(
      (a) =>
        `<div class="trace-item"><strong>${escapeHtml(a.role)}</strong> · ${escapeHtml(a.model)}<br/>` +
        `${a.input_tokens + a.cache_creation_tokens + a.cache_read_tokens} input tokens · $${a.cost.toFixed(4)}` +
        ((a.tool_calls || []).length
          ? `<br/>${a.tool_calls.map((t) => escapeHtml(`${t.tool} → ${t.result_ref}`)).join("<br/>")}`
          : "") +
        `</div>`
    )
    .join("");
  const place =
    isPackage || detail.kind === "module"
      ? detail.path
      : `${detail.path}:${detail.span[0]}-${detail.span[1]}`;

  pane.className = "";
  pane.innerHTML = `
    <header class="node-head">
      <div class="node-kind">${isPackage ? "package" : escapeHtml(detail.kind)}</div>
      <h2>${escapeHtml(detail.label.split(/[.:]/).pop())}</h2>
      <div class="meta">${escapeHtml(place)}</div>
      <div class="state-line"><span class="badge ${detail.state}">${BADGES[detail.state] || "?"}</span>
        ${escapeHtml(STATE_LABEL[detail.state] || detail.state)}</div>
      ${rolledUpHtml(detail)}
    </header>
    ${findings ? `<section class="card"><h3>Findings</h3><ul class="findings">${findings}</ul></section>` : ""}
    <section class="card ${diverges ? "diverges" : ""}">
      <h3>Is <span>what the code does</span></h3>
      ${detail.is ? renderSummary(detail.is.text) : '<div class="muted">No summary yet.</div>'}
    </section>
    <section class="card" id="connections-card" hidden><h3>Connections</h3></section>
    <section class="card ${diverges ? "diverges" : ""}">
      <h3>Ought <span>approved design</span></h3>
      ${detail.ought ? `<div>${escapeHtml(detail.ought.text)}</div>${ratified}` : '<div class="muted">No approved design.</div>'}
    </section>
    ${isContainer ? "" : `<section class="card"><h3>Tests</h3>${testsHtml(cov)}</section>`}
    ${traces ? `<details class="card"><summary>AI call details</summary>${traces}</details>` : ""}
  `;
  document.querySelector(".inspector-pane").scrollTop = 0;
  for (const b of pane.querySelectorAll("[data-node]")) b.onclick = () => selectNode(b.dataset.node);
  if (scopeGraph) {
    const card = document.getElementById("connections-card");
    card.hidden = !renderConnections(card, nodeId, scopeGraph);
  }
}

function showGraph(graph) {
  state.graph = graph;
  state.layout = computeStableLayout(graph);
  renderOutline();
  renderGraph();
}

async function init() {
  if (window.matchMedia && window.matchMedia("(prefers-color-scheme: dark)").matches) {
    document.documentElement.setAttribute("data-theme", "dark");
  }
  document.getElementById("theme-toggle").onclick = () => {
    const cur = document.documentElement.getAttribute("data-theme");
    document.documentElement.setAttribute("data-theme", cur === "dark" ? "light" : "dark");
  };

  const [run, root, nodeIndex, registry] = await Promise.all([
    fetchJson("runs/latest.json"),
    fetchJson("graph/root.json"),
    fetchJson("nodes/index.json"),
    fetchJson("overlays/index.json"),
  ]);
  Object.assign(state, { run, nodeIndex, overlaysRegistry: registry });
  state.rootNodes = new Map(root.nodes.map((n) => [n.id, n]));
  state.agents = await fetchJson(`runs/${run.run_id}/agents.json`).catch(() => []);

  document.getElementById("run-meta").textContent = Object.entries(run.state_counts || {})
    .map(([s, count]) => `${count} ${(STATE_LABEL[s] || s).toLowerCase()}`)
    .join(" · ");
  const runLink = run.actions_run_url
    ? ` · <a href="${escapeHtml(run.actions_run_url)}" target="_blank" rel="noopener">Actions run</a>`
    : "";
  document.getElementById("footer-info").innerHTML =
    `Run <code>${escapeHtml(run.run_id)}</code> · commit <code>${escapeHtml(run.commit_sha)}</code>` +
    ` · design <code>${escapeHtml(run.design_version)}</code> · ${escapeHtml(run.started_at)}${runLink}`;

  const present = new Set(root.nodes.map((n) => n.state));
  document.getElementById("legend").innerHTML =
    Object.keys(BADGES)
      .filter((s) => present.has(s))
      .map((s) => `<span><b class="badge ${s}">${BADGES[s]}</b> ${STATE_LABEL[s]}</span>`)
      .join("") + "<span>— calls</span><span>┄ imports</span>";

  const scopeSel = document.getElementById("scope-select");
  for (const s of [...new Set(root.nodes.map((n) => packageOf(n.id)))].sort()) {
    const opt = document.createElement("option");
    opt.value = s;
    opt.textContent = s;
    scopeSel.append(opt);
  }
  scopeSel.onchange = async () => showGraph(await fetchJson(`graph/${safeFilename(scopeSel.value)}.json`));

  renderOverlayToggles();
  showGraph(root);
  // Open on the first function that needs attention.
  const first = root.nodes
    .filter((n) => n.kind === "function")
    .sort((a, b) => (b.state === "needs_correction") - (a.state === "needs_correction") || byId(a, b))[0];
  if (first) selectNode(first.id);
}

init().catch((err) => {
  document.getElementById("run-meta").textContent = `Error: ${err.message}`;
  console.error(err);
});
