// The Review Surface — zero-CDN static graph viewer.
// Key invariant: columns are rigid. Overlays never move anything, and opening a card only pushes
// down the cards below it in the same column.

import "./theme.js";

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
  contested: "Contested",
  accepted: "Accepted",
  content_changed: "Changed since it was accepted",
  stale_dependency: "Something it uses has changed",
};

const state = {
  dataBase: document.body.dataset.base || "../data", // the VS Code extension sets data-base
  run: null,
  graph: null,
  rootNodes: new Map(), // every node in the project, by id
  nodeIndex: {},
  overlaysRegistry: [],
  activeOverlays: [],
  overlayData: new Map(),
  selectedNodeId: null,
  focus: null, // the item the graph is limited to, "layer:<name>", or null for the whole project
  view: "folders", // how the whole project is grouped: "layers" or "folders"
  layers: null, // layers.json: each layer and its files, or null for older results
  layerOf: new Map(), // node id -> layer name
  expanded: new Set(), // outline rows that are open: node ids, or "L|layer" and "L|layer|id"
  zoom: 1,
  cards: new Map(), // node id -> elements of its card in the graph
  columnWidths: new Map(), // package -> width the user dragged it to
  agents: [],
  session: { writable: false, reviewer: "" },
};

// Set only inside the VS Code extension, which saves reviews and opens help for the page.
const vscode = window.acquireVsCodeApi ? window.acquireVsCodeApi() : null;

function safeFilename(nodeId) {
  // Capitals are marked, because `Cart` and `cart` are the same file on many computers.
  return nodeId.replaceAll("/", "_").replaceAll(":", "__").replace(/[A-Z]/g, "$&~");
}

async function fetchJson(relPath) {
  const res = await fetch(`${state.dataBase}/${relPath}`);
  if (!res.ok) throw new Error(`Failed to fetch ${relPath}: ${res.status}`);
  return res.json();
}

// The folder a module sits in, or the module itself if it is a folder. Each gets a column. Folders
// that only hold one other folder, such as src/main/java, share the column of the folder inside.
function columnsOf(nodes) {
  const modules = nodes.filter((n) => n.kind === "module");
  const known = new Set(modules.map((n) => n.id));
  const inside = new Map();
  for (const n of modules) {
    if (known.has(n.parent)) inside.set(n.parent, [...(inside.get(n.parent) ?? []), n.id]);
  }
  const folderColumn = (id) => {
    const [only, ...others] = inside.get(id);
    return !others.length && inside.has(only) ? folderColumn(only) : id;
  };
  const column = (n) => {
    if (inside.has(n.id)) return folderColumn(n.id);
    return known.has(n.parent) ? n.parent : "Files";
  };
  return new Map(modules.map((n) => [n.id, column(n)]));
}
const moduleOf = (id) => id.split(":")[0];
const isInside = (id, scope) =>
  id === scope || id.startsWith(`${scope}.`) || id.startsWith(`${scope}:`);
const byId = (a, b) => a.id.localeCompare(b.id);
const LAYER = "layer:";
const layerName = (focus) => (focus?.startsWith(LAYER) ? focus.slice(LAYER.length) : null);
// Is this node part of what the graph is limited to: one item, or one layer?
const inFocus = (id, focus = state.focus) => {
  const layer = layerName(focus);
  return layer ? state.layerOf.get(id) === layer : isInside(id, focus);
};

// ---------- Main graph: packages are columns, modules are cards, functions sit inside ----------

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

// Boxes are card headers, so lines stay attached to the title when a card is open.
function edgePath(a, b) {
  if (a.col === b.col) {
    // Same column: bow out into the gap on the right so the line never crosses a card.
    const out = Math.max(a.right, b.right) + Math.min(56, 22 + Math.abs(b.y - a.y) * 0.1);
    return `M ${a.right} ${a.y} C ${out} ${a.y}, ${out} ${b.y}, ${b.right + 3} ${b.y}`;
  }
  const right = b.left > a.left;
  const ax = right ? a.right : a.left;
  const bx = right ? b.left - 3 : b.right + 3;
  const mid = (ax + bx) / 2;
  return `M ${ax} ${a.y} C ${mid} ${a.y}, ${mid} ${b.y}, ${bx} ${b.y}`;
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
  el.onclick = () => openLinked(nodeId);
  el.onkeydown = (ev) => {
    if (ev.key === "Enter" || ev.key === " ") {
      ev.preventDefault();
      openLinked(nodeId);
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

function makeCard(n, kind) {
  const root = document.createElement("div");
  root.className = `node ${kind}${n.external ? " external" : ""}`;
  root.dataset.id = n.id;
  const head = document.createElement("button");
  head.type = "button";
  head.className = "node-head-row";
  head.setAttribute("aria-expanded", "false");
  head.innerHTML =
    '<span class="chevron" aria-hidden="true"></span><span class="node-label"></span>' +
    '<span class="metric"></span><span class="badge"></span>';
  head.querySelector(".node-label").textContent = n.label;
  head.onclick = () => toggleCard(n.id);
  const drop = document.createElement("div");
  drop.className = "drop";
  drop.hidden = true;
  drop.onkeydown = (ev) => {
    if (ev.key === "Escape") {
      setOpen(n.id, false);
      head.focus();
    }
  };
  root.append(head, drop);
  state.cards.set(n.id, { root, head, drop });
  return root;
}

// ---------- Widths the user can drag ----------

function redraw() {
  applyZoom();
  drawEdges();
}

// A bar that sets a width by dragging or with the arrow keys; double-click goes back to automatic.
// `side` is the edge of the resized box the bar sits on. `scale` is screen pixels per width unit.
function makeResizer({ label, side, min, max, width, setWidth, scale = () => 1 }) {
  const bar = document.createElement("div");
  bar.className = "resizer";
  bar.tabIndex = 0;
  bar.title = "Drag to change the width. Double-click to reset.";
  bar.setAttribute("role", "separator");
  bar.setAttribute("aria-orientation", "vertical");
  bar.setAttribute("aria-label", label);
  const dir = side === "right" ? 1 : -1;
  const set = (value) => {
    setWidth(value === null ? null : Math.round(Math.min(max(), Math.max(min, value))));
    bar.setAttribute("aria-valuenow", String(Math.round(width())));
  };
  let grab = null; // where on the bar the pointer took hold
  bar.onpointerdown = (ev) => {
    if (ev.button !== 0) return;
    ev.preventDefault();
    ev.stopPropagation();
    grab = ev.clientX - bar.getBoundingClientRect().left;
    bar.setPointerCapture(ev.pointerId);
    bar.classList.add("active");
  };
  bar.onpointermove = (ev) => {
    if (grab === null) return;
    // The graph is centred, so the edge can move less than the width does: repeat until it meets
    // the pointer.
    for (let i = 0; i < 6; i++) {
      const off = ev.clientX - grab - bar.getBoundingClientRect().left;
      const before = width();
      if (Math.abs(off) < 1) break;
      set(before + (dir * off) / scale());
      if (width() === before) break;
    }
  };
  bar.onpointerup = bar.onpointercancel = () => {
    grab = null;
    bar.classList.remove("active");
  };
  bar.ondblclick = () => set(null);
  bar.onkeydown = (ev) => {
    if (ev.key !== "ArrowLeft" && ev.key !== "ArrowRight") return;
    ev.preventDefault();
    set(width() + dir * (ev.key === "ArrowRight" ? 24 : -24));
  };
  return bar;
}

function columnResizer(column, pkg) {
  const apply = () => {
    const w = state.columnWidths.get(pkg);
    if (w) column.style.setProperty("--w", `${w}px`);
    else column.style.removeProperty("--w");
  };
  apply();
  return makeResizer({
    label: `Width of ${pkg}`,
    side: "right",
    min: 240,
    max: () => 1100,
    width: () => column.offsetWidth,
    scale: () => state.zoom,
    setWidth: (w) => {
      if (w === null) state.columnWidths.delete(pkg);
      else state.columnWidths.set(pkg, w);
      apply();
      redraw();
    },
  });
}

function setUpInspectorWidth() {
  const workspace = document.querySelector(".workspace");
  const pane = document.querySelector(".inspector-pane");
  const outline = document.querySelector(".outline-pane");
  // The graph always keeps some room.
  const max = () => Math.max(260, workspace.clientWidth - outline.offsetWidth - 280);
  const bar = makeResizer({
    label: "Width of the side panel",
    side: "left",
    min: 260,
    max,
    width: () => pane.offsetWidth,
    setWidth: (w) => {
      if (w === null) workspace.style.removeProperty("--inspector");
      else workspace.style.setProperty("--inspector", `${w}px`);
    },
  });
  bar.classList.add("inspector-resizer");
  workspace.append(bar);
  window.addEventListener("resize", () => {
    if (workspace.style.getPropertyValue("--inspector") && pane.offsetWidth > max()) {
      workspace.style.setProperty("--inspector", `${max()}px`);
    }
  });
}

// ---------- One topic: who uses it on the left, its parts in calling order, what it uses on the right

// Groups items into columns so that links run from left to right. Loops are cut where they close.
function layersOf(ids, links) {
  const next = new Map(ids.map((id) => [id, []]));
  for (const { src, dst } of links) if (src !== dst) next.get(src).push(dst);
  const mark = new Map();
  const order = [];
  const forward = [];
  const visit = (id) => {
    mark.set(id, "open");
    for (const to of next.get(id)) {
      if (mark.get(to) === "open") continue;
      forward.push([id, to]);
      if (!mark.has(to)) visit(to);
    }
    mark.set(id, "done");
    order.unshift(id);
  };
  const hasCaller = new Set(links.filter((l) => l.src !== l.dst).map((l) => l.dst));
  for (const id of [...ids].sort((a, b) => hasCaller.has(b) - hasCaller.has(a))) {
    if (!hasCaller.has(id)) visit(id);
  }
  for (const id of ids) if (!mark.has(id)) visit(id);
  const depth = new Map(ids.map((id) => [id, 0]));
  for (const id of order) {
    for (const [from, to] of forward) {
      if (from === id) depth.set(to, Math.min(4, Math.max(depth.get(to), depth.get(id) + 1)));
    }
  }
  const layers = [];
  for (const id of ids) (layers[depth.get(id)] ??= []).push(id);
  return layers.filter(Boolean);
}

// Splits columns that would run off the screen, while there is room for more columns.
function splitTall(layers, heightOf) {
  const total = (list) => list.reduce((sum, id) => sum + heightOf(id), 0);
  const stage = document.querySelector(".graph-stage");
  for (let limit = Math.max(360, stage.clientHeight - 90); ; limit *= 1.25) {
    const out = [];
    for (const layer of layers) {
      let column = [];
      for (const id of layer) {
        if (column.length && total(column) + heightOf(id) > limit) {
          out.push(column);
          column = [];
        }
        column.push(id);
      }
      out.push(column);
    }
    if (out.length <= Math.max(3, layers.length)) return out;
  }
}

function groupCard(node, parts) {
  const card = makeCard(node, "module");
  if (parts.length) {
    const list = document.createElement("div");
    list.className = "parts";
    list.append(...parts.map((n) => makeCard(n, "part")));
    card.append(list);
  }
  return card;
}

function buildFocus(host, scope) {
  const all = state.rootNodes;
  const edges = visibleEdges(state.graph);
  const layer = layerName(scope);
  const inside = [...all.values()].filter((n) => inFocus(n.id, scope)).sort(byId);
  const files = inside.filter((n) => n.kind === "module");
  const isFolder = Boolean(layer) || files.some((n) => n.id !== scope);
  // A layer's files are grouped by the folder they sit in.
  const columnOf = layer
    ? new Map(files.map((n) => [n.id, n.parent ?? "Files"]))
    : columnsOf(files);
  const folders = isFolder ? [...new Set(columnOf.values())] : [];
  const columns = [];

  // What each column is made of: folders, files, or the classes and functions of one file.
  const units = new Map(); // id -> the nodes it shows
  if (isFolder) {
    for (const n of files) {
      if (files.some((f) => f.parent === n.id)) continue; // a folder is a column, not a card
      units.set(n.id, inside.filter((p) => p.kind !== "module" && moduleOf(p.id) === n.id));
    }
  } else {
    const parts = inside.filter((n) => n.kind !== "module");
    for (const n of parts) {
      if (parts.some((p) => p.id !== n.id && isInside(n.id, p.id))) continue; // sits in its class
      units.set(n.id, parts.filter((p) => p.id !== n.id && isInside(p.id, n.id)));
    }
    // The file itself, when it has nothing in it or links that belong to no single function.
    const own = edges.some((e) => e.src === scope || e.dst === scope);
    if (files.length && (own || !units.size)) units.set(scope, []);
  }
  const unitOf = new Map();
  for (const [id, parts] of units) for (const n of [{ id }, ...parts]) unitOf.set(n.id, id);
  const links = edges
    .map((e) => ({ src: unitOf.get(e.src), dst: unitOf.get(e.dst) }))
    .filter((l) => l.src && l.dst);
  const makeUnit = (id) => {
    if (isFolder || units.get(id).length) return groupCard(all.get(id), units.get(id));
    const n = all.get(id);
    return makeCard(id === scope && n.kind === "module" ? { ...n, label: `${n.label} (whole file)` } : n, "part");
  };
  const heightOf = (id) => (isFolder || units.get(id).length ? 62 : 48) + units.get(id).length * 42;

  const ids = [...units.keys()];
  if (folders.length > 1) {
    const folderOf = (id) => columnOf.get(id);
    const used = folders.filter((f) => ids.some((id) => folderOf(id) === f));
    const between = links.map((l) => ({ src: folderOf(l.src), dst: folderOf(l.dst) }));
    const linked = (f) => between.some((l) => l.src !== l.dst && (l.src === f || l.dst === f));
    const order = layersOf(used, between).flat();
    for (const folder of [...order.filter(linked), ...order.filter((f) => !linked(f))]) {
      const cards = ids.filter((id) => folderOf(id) === folder).map(makeUnit);
      if (all.has(folder)) cards.unshift(makeCard(all.get(folder), "package"));
      columns.push({ key: folder, cards });
    }
  } else {
    splitTall(layersOf(ids, links), heightOf).forEach((column, i) =>
      columns.push({ key: `${scope}#${i}`, cards: column.map(makeUnit) })
    );
  }

  // Code outside the topic: only the functions it is linked to, grouped by file.
  const outside = new Map(); // file -> { parts, balance }
  for (const e of edges) {
    const other = unitOf.has(e.src) ? e.dst : unitOf.has(e.dst) ? e.src : null;
    if (!other || inFocus(other, scope) || !all.has(other)) continue;
    const file = outside.get(moduleOf(other)) ?? { parts: new Set(), balance: 0 };
    if (other !== moduleOf(other)) file.parts.add(other);
    file.balance += other === e.src ? 1 : -1;
    outside.set(moduleOf(other), file);
  }
  // Outside a layer, say which layer each neighbour belongs to.
  const named = (id) => {
    const n = all.get(id);
    return layer && state.layerOf.has(id) ? { ...n, label: `${n.label} · ${state.layerOf.get(id)}` } : n;
  };
  const outsideColumn = (title, wanted) => {
    const cards = [...outside]
      .filter(([, file]) => wanted(file.balance))
      .sort(([a], [b]) => a.localeCompare(b))
      .map(([id, file]) => {
        const card = groupCard(named(id), [...file.parts].sort().map((p) => all.get(p)));
        card.classList.add("outside");
        return card;
      });
    if (!cards.length) return null;
    const caption = document.createElement("div");
    caption.className = "column-title";
    caption.textContent = title;
    return { key: `${scope}#${title}`, cards: [caption, ...cards] };
  };
  const users = outsideColumn("Used by", (balance) => balance > 0);
  const used = outsideColumn("Uses", (balance) => balance <= 0);
  for (const { key, cards } of [users, ...columns, used].filter(Boolean)) {
    const column = document.createElement("div");
    column.className = "column";
    column.append(...cards, columnResizer(column, key));
    host.append(column);
  }
}

// ---------- Layers: Front end, API, Logic, Data, Background jobs, Operations ----------

// The most urgent state in a layer, in the engine's order (BADGES lists them that way).
function layerState(name) {
  const found = new Set(
    [...state.rootNodes.values()].filter((n) => state.layerOf.get(n.id) === name).map((n) => n.state)
  );
  return Object.keys(BADGES).find((s) => found.has(s)) ?? "unverified";
}

const fileName = (n) => (n.path ? n.path.split("/").pop() : n.label);

// The whole project as one lane per layer, with a card for each file. Lines join files.
function buildLayerOverview(host) {
  for (const l of state.layers.layers) {
    const column = document.createElement("div");
    column.className = "column lane";
    const head = document.createElement("button");
    head.type = "button";
    head.className = "lane-head";
    const worst = layerState(l.name);
    head.innerHTML =
      '<span class="lane-name"></span><span class="badge"></span><span class="lane-about"></span>';
    head.querySelector(".lane-name").textContent = l.name;
    head.querySelector(".badge").className = `badge ${worst}`;
    head.querySelector(".badge").textContent = BADGES[worst] || "?";
    head.querySelector(".lane-about").textContent =
      `${l.modules.length} file${l.modules.length === 1 ? "" : "s"} · ${l.about}`;
    head.title = `Show only the ${l.name} layer`;
    head.onclick = () => showTopic(`${LAYER}${l.name}`);
    column.append(head);
    for (const m of l.modules) {
      const n = state.rootNodes.get(m.id);
      if (n) column.append(makeCard({ ...n, label: fileName(n) }, "module"));
    }
    column.append(columnResizer(column, `${LAYER}${l.name}`));
    host.append(column);
  }
}

// In the layer overview only files have cards, so calls between functions join their files.
function overviewEdges(edges) {
  if (state.focus || state.view !== "layers" || !state.layers) return edges;
  const out = new Map();
  for (const e of edges) {
    const src = moduleOf(e.src);
    const dst = moduleOf(e.dst);
    const key = `${src}->${dst}`;
    if (src === dst || (out.has(key) && out.get(key).kind === "calls")) continue;
    out.set(key, { ...e, src, dst });
  }
  return [...out.values()];
}

// The side panel for a layer: what it is for, its files and why each is there.
function showLayerDetails(name) {
  state.selectedNodeId = null;
  renderOutline();
  renderGraph();
  const layer = state.layers.layers.find((l) => l.name === name);
  const pane = document.getElementById("inspector-content");
  if (!layer) return;
  const worst = layerState(name);
  const counts = {};
  for (const n of state.rootNodes.values()) {
    if (state.layerOf.get(n.id) === name) counts[n.state] = (counts[n.state] ?? 0) + 1;
  }
  const links = (side) =>
    state.layers.links
      .filter((l) => l[side] === name)
      .map((l) => {
        const other = side === "src" ? l.dst : l.src;
        return `<li><button type="button" class="link" data-layer="${escapeHtml(other)}">${escapeHtml(other)}</button> · ${l.weight} link${l.weight === 1 ? "" : "s"}</li>`;
      })
      .join("");
  const uses = links("src");
  const usedBy = links("dst");
  const files = layer.modules
    .map((m) => {
      const n = state.rootNodes.get(m.id);
      if (!n) return "";
      const tag = m.status && m.status !== "ratified" ? ` <span class="map-tag ${m.status}">${MAP_LABEL[m.status]}</span>` : "";
      return `<li><span class="badge ${n.state}">${BADGES[n.state] || "?"}</span> <button type="button" class="link" data-node="${escapeHtml(n.id)}">${escapeHtml(n.path || n.id)}</button>${tag}<div class="muted">${escapeHtml(m.reason)}</div></li>`;
    })
    .join("");
  pane.className = "";
  pane.innerHTML = `
    <header class="node-head">
      <div class="node-kind">layer</div>
      <h2>${escapeHtml(name)}</h2>
      <div class="meta">${escapeHtml(layer.about)}</div>
      <div class="state-line"><span class="badge ${worst}">${BADGES[worst] || "?"}</span>
        ${Object.entries(counts)
          .map(([s, c]) => `${c} ${escapeHtml((STATE_LABEL[s] || s).toLowerCase())}`)
          .join(" · ")}</div>
    </header>
    ${uses ? `<section class="card"><h3>Uses</h3><ul class="plain">${uses}</ul></section>` : ""}
    ${usedBy ? `<section class="card"><h3>Used by</h3><ul class="plain">${usedBy}</ul></section>` : ""}
    ${layerMapHtml(name)}
    ${layerBreaksHtml(name)}
    <section class="card"><h3>Files <span>and why they are in this layer</span></h3><ul class="plain layer-files">${files}</ul></section>
  `;
  wireApproveButtons(pane, () => showLayerDetails(name));
  document.querySelector(".inspector-pane").scrollTop = 0;
  for (const b of pane.querySelectorAll("[data-node]")) b.onclick = () => showTopic(b.dataset.node);
  for (const b of pane.querySelectorAll("[data-layer]")) b.onclick = () => showTopic(`${LAYER}${b.dataset.layer}`);
}

function renderTrail() {
  const trail = document.getElementById("graph-trail");
  const path = [];
  for (let n = state.rootNodes.get(state.focus); n; n = state.rootNodes.get(n.parent)) path.unshift(n);
  // In the layers view, a file is reached through its layer rather than its folders.
  const layer = layerName(state.focus) ?? (state.view === "layers" ? state.layerOf.get(state.focus) : null);
  if (layer) {
    const fileAt = path.findIndex((n) => n.kind === "module" && state.layerOf.has(n.id));
    path.splice(0, fileAt < 0 ? path.length : fileAt, { id: `${LAYER}${layer}`, label: `${layer} layer` });
  }
  const sw = document.getElementById("view-switch");
  sw.hidden = Boolean(state.focus) || !state.layers;
  for (const b of sw.querySelectorAll("button")) b.setAttribute("aria-pressed", b.dataset.view === state.view);
  trail.innerHTML = "";
  for (const n of [null, ...path]) {
    if (n) trail.append(Object.assign(document.createElement("span"), { textContent: "›" }));
    const step = document.createElement("button");
    step.type = "button";
    step.className = "link";
    step.textContent = n ? n.label : "Whole project";
    if ((n?.id ?? null) === state.focus) step.setAttribute("aria-current", "true");
    step.onclick = () => (n ? showTopic(n.id) : showTopic(null));
    trail.append(step);
  }
}

// Limits the graph to one item or one layer, or shows the whole project again.
async function showTopic(id) {
  state.focus = id;
  state.zoom = 1;
  showGraph();
  if (!id) return state.view === "layers" && state.layers ? fitWidth(0.6) : applyZoom();
  fitWidth();
  if (layerName(id)) return showLayerDetails(layerName(id));
  if (state.rootNodes.get(id).kind === "function") await toggleCard(id);
  else await selectNode(id);
}

// Links in the side panel can point to something the graph is not showing.
function openLinked(id) {
  return state.cards.has(id) ? selectNode(id) : showTopic(id);
}

// Builds the cards once per topic. Everything after that only updates them.
function buildGraph() {
  const host = document.getElementById("graph-columns");
  host.innerHTML = "";
  host.classList.toggle("topic", Boolean(state.focus));
  state.cards = new Map();
  renderTrail();
  if (state.focus) return buildFocus(host, state.focus);
  if (state.view === "layers" && state.layers) return buildLayerOverview(host);
  const nodes = [...state.graph.nodes].sort(byId);
  const columnOf = columnsOf(nodes);
  for (const pkg of [...new Set(columnOf.values())]) {
    const column = document.createElement("div");
    column.className = "column";
    for (const mod of nodes.filter((n) => columnOf.get(n.id) === pkg)) {
      const card = makeCard(mod, mod.id === pkg ? "package" : "module");
      const parts = nodes.filter((n) => n.kind !== "module" && moduleOf(n.id) === mod.id);
      if (parts.length) {
        const list = document.createElement("div");
        list.className = "parts";
        list.append(...parts.map((n) => makeCard(n, "part")));
        card.append(list);
      }
      column.append(card);
    }
    column.append(columnResizer(column, pkg));
    host.append(column);
  }
}

function renderGraph() {
  const complexity = overlayValues("complexity");
  const coupling = overlayValues("coupling");
  const cohesion = overlayValues("cohesion");
  const hotspots = overlayValues("hotspots");
  const coverage = overlayValues("coverage");
  for (const n of state.graph.nodes) {
    const card = state.cards.get(n.id);
    if (!card) continue;
    const { root, head } = card;
    const css = STATE_CSS[n.state] || STATE_CSS.unverified;
    const isPart = root.classList.contains("part");
    root.style.setProperty("--state", css.stroke);
    root.style.setProperty("--state-bg", css.fill);
    root.classList.toggle("selected", state.selectedNodeId === n.id);
    // One visual channel per overlay, drawn with shadows and outlines so nothing moves.
    const grow = complexity && isPart ? Math.min(6, Number(complexity[n.id] || 1)) : 0;
    const thick = coupling ? Math.min(5, 1 + Number(coupling[n.id] || 0) * 0.6) : 0;
    root.style.setProperty("--grow", `${grow}px`);
    root.style.setProperty("--thick", `${thick}px`);
    root.style.setProperty("--tint", cohesion ? Math.max(0.2, Number(cohesion[n.id] ?? 1)) : 1);
    root.classList.toggle("hot", Boolean(hotspots) && Number(hotspots[n.id] || 0) >= 6);
    const metrics = [];
    if (complexity && isPart) metrics.push(`cc ${complexity[n.id] ?? 1}`);
    if (coverage && isPart) metrics.push(`${Math.round(Number(coverage[n.id] || 0) * 100)}%`);
    head.querySelector(".metric").textContent = metrics.join(" · ");
    const badge = head.querySelector(".badge");
    badge.className = `badge ${n.state}`;
    badge.textContent = BADGES[n.state] || "?";
    head.title = `${n.id}: ${STATE_LABEL[n.state] || n.state}`;
  }
  drawEdges();
}

function drawEdges() {
  const svg = document.getElementById("graph-edges");
  const back = document.getElementById("graph-edges-back"); // behind the cards
  back.innerHTML = "";
  back.append(arrowDefs("back"));
  const columns = [...document.getElementById("graph-columns").children];
  const origin = document.getElementById("graph-canvas").getBoundingClientRect();
  svg.innerHTML = "";
  svg.append(arrowDefs("arrow"));
  const box = (id) => {
    const card = state.cards.get(id);
    if (!card) return null;
    const h = card.head.getBoundingClientRect();
    const frame = (card.root.closest(".module") ?? card.head).getBoundingClientRect();
    return {
      frame: {
        left: (frame.left - origin.left) / state.zoom,
        right: (frame.right - origin.left) / state.zoom,
      },
      left: (h.left - origin.left) / state.zoom,
      right: (h.right - origin.left) / state.zoom,
      y: (h.top - origin.top + h.height / 2) / state.zoom,
      col: columns.indexOf(card.root.closest(".column")),
    };
  };
  const cycles = new Set(overlayEdges("cycles").map((e) => `${e.src}->${e.dst}`));
  const layers = new Set(overlayEdges("layers").map((e) => `${e.src}->${e.dst}`));
  // Selecting the whole topic would highlight every line, which highlights nothing.
  const sel = state.selectedNodeId === state.focus ? null : state.selectedNodeId;
  const touchesSelection = (e) => sel && (isInside(e.src, sel) || isInside(e.dst, sel));
  const edges = overviewEdges(visibleEdges(state.graph, new Set([...cycles, ...layers])));
  const anySelected = edges.some(touchesSelection);
  for (const e of edges) {
    const a = box(e.src);
    const b = box(e.dst);
    if (!a || !b) continue;
    if (state.focus && !inFocus(e.src) && !inFocus(e.dst)) continue;
    const key = `${e.src}->${e.dst}`;
    // These findings are about whole files. Mark the calls when a file has no card of its own.
    const files = `${moduleOf(e.src)}->${moduleOf(e.dst)}`;
    const noCard = !state.cards.has(moduleOf(e.src)) || !state.cards.has(moduleOf(e.dst));
    const found = (set) => set.has(key) || (noCard && set.has(files));
    const alert = found(cycles) || found(layers);
    const kind = alert ? "alert" : touchesSelection(e) ? "focus" : "base";
    // A line that passes other columns goes behind their cards, from the outer edge of its own.
    const passes = Math.abs(a.col - b.col) > 1;
    (passes ? back : svg).append(
      svgEl("path", {
        d: passes ? edgePath({ ...a, ...a.frame }, { ...b, ...b.frame }) : edgePath(a, b),
        class: `edge ${kind}${kind === "base" && anySelected ? " dim" : ""}`,
        "stroke-dasharray": found(layers) ? "6 4" : e.kind === "imports" ? "3 3" : "none",
        "marker-end": `url(#${passes ? "back" : "arrow"}-${kind})`,
      })
    );
  }
  for (const d of overlayEdges("duplicates")) {
    const a = box(d.src);
    const b = box(d.dst);
    if (a && b) svg.append(svgEl("path", { d: edgePath(a, b), class: "edge duplicate" }));
  }
}

// ---------- Moving around without scrollbars ----------

function updateFades() {
  const stage = document.querySelector(".graph-stage");
  const fade = (side, hidden) => stage.style.setProperty(`--fade-${side}`, hidden > 1 ? "28px" : "0px");
  fade("top", stage.scrollTop);
  fade("bottom", stage.scrollHeight - stage.clientHeight - stage.scrollTop);
  fade("left", stage.scrollLeft);
  fade("right", stage.scrollWidth - stage.clientWidth - stage.scrollLeft);
}

const ZOOM_MIN = 0.4;
const ZOOM_MAX = 2;

// Zooming scales the drawing as a whole, so cards never re-wrap or change places.
function applyZoom() {
  const stage = document.querySelector(".graph-stage");
  const canvas = document.getElementById("graph-canvas");
  const sizer = document.getElementById("graph-sizer");
  const pad = parseFloat(getComputedStyle(stage).paddingLeft) * 2;
  canvas.style.width = `${stage.clientWidth - pad}px`;
  canvas.style.transform = `scale(${state.zoom})`;
  sizer.style.width = `${canvas.offsetWidth * state.zoom}px`;
  sizer.style.height = `${canvas.offsetHeight * state.zoom}px`;
  document.getElementById("zoom-reset").textContent = `${Math.round(state.zoom * 100)}%`;
  document.getElementById("zoom-out").disabled = state.zoom <= ZOOM_MIN;
  document.getElementById("zoom-in").disabled = state.zoom >= ZOOM_MAX;
  updateFades();
}

// Keeps the point at (x, y) on screen in place; defaults to the middle of the graph.
function zoomTo(zoom, x, y) {
  const stage = document.querySelector(".graph-stage");
  const canvas = document.getElementById("graph-canvas");
  const view = stage.getBoundingClientRect();
  const px = x ?? view.left + view.width / 2;
  const py = y ?? view.top + view.height / 2;
  const before = canvas.getBoundingClientRect();
  const old = state.zoom;
  state.zoom = Math.min(ZOOM_MAX, Math.max(ZOOM_MIN, zoom));
  const ratio = state.zoom / old;
  applyZoom();
  const after = canvas.getBoundingClientRect();
  stage.scrollBy(
    after.left + (px - before.left) * ratio - px,
    after.top + (py - before.top) * ratio - py
  );
}

function zoomToFit() {
  const stage = document.querySelector(".graph-stage");
  const canvas = document.getElementById("graph-canvas");
  const pad = parseFloat(getComputedStyle(stage).paddingLeft) * 2;
  zoomTo(
    Math.min(
      1,
      (stage.clientWidth - pad) / canvas.offsetWidth,
      (stage.clientHeight - pad) / canvas.offsetHeight
    )
  );
  stage.scrollTo(0, 0);
}

// Shrinks a wide graph a little, but never so far that the text is hard to read.
function fitWidth(least = 0.75) {
  const stage = document.querySelector(".graph-stage");
  const canvas = document.getElementById("graph-canvas");
  const pad = parseFloat(getComputedStyle(stage).paddingLeft) * 2;
  zoomTo(Math.min(1, Math.max(least, (stage.clientWidth - pad) / canvas.offsetWidth)));
  stage.scrollTo(0, 0);
}

function setUpZoom() {
  const step = (dir) => zoomTo((Math.round(state.zoom * 10) + dir) / 10);
  document.getElementById("zoom-out").onclick = () => step(-1);
  document.getElementById("zoom-in").onclick = () => step(1);
  document.getElementById("zoom-reset").onclick = () => zoomTo(1);
  document.getElementById("zoom-fit").onclick = zoomToFit;
  // Browsers report a trackpad pinch as a wheel event with ctrlKey set.
  document.querySelector(".graph-stage").addEventListener(
    "wheel",
    (ev) => {
      if (!ev.ctrlKey && !ev.metaKey) return;
      ev.preventDefault();
      const delta = Math.max(-50, Math.min(50, ev.deltaY));
      zoomTo(state.zoom * Math.exp(-delta * 0.01), ev.clientX, ev.clientY);
    },
    { passive: false }
  );
}

function setUpPanning() {
  const stage = document.querySelector(".graph-stage");
  let last = null;
  stage.addEventListener("scroll", updateFades, { passive: true });
  new ResizeObserver(applyZoom).observe(stage);
  stage.addEventListener("pointerdown", (ev) => {
    // Touch already scrolls, and text in an open card must stay selectable.
    if (ev.pointerType !== "mouse" || ev.button !== 0 || ev.target.closest("button, .drop, .resizer")) return;
    last = { x: ev.clientX, y: ev.clientY };
    stage.setPointerCapture(ev.pointerId);
    stage.classList.add("dragging");
  });
  stage.addEventListener("pointermove", (ev) => {
    if (!last) return;
    stage.scrollBy(last.x - ev.clientX, last.y - ev.clientY);
    last = { x: ev.clientX, y: ev.clientY };
  });
  const stop = () => {
    last = null;
    stage.classList.remove("dragging");
  };
  stage.addEventListener("pointerup", stop);
  stage.addEventListener("pointercancel", stop);
}

// ---------- Dropdown inside a card ----------

const isOpen = (id) => Boolean(state.cards.get(id) && !state.cards.get(id).drop.hidden);

function setOpen(id, open) {
  const { root, head, drop } = state.cards.get(id);
  drop.hidden = !open;
  head.setAttribute("aria-expanded", String(open));
  root.classList.toggle("open", open);
  // A column is wide while it has an open card. Keep the clicked title where it was on screen.
  const column = root.closest(".column");
  const before = head.getBoundingClientRect().left;
  column.classList.toggle("wide", Boolean(column.querySelector(".node.open")));
  redraw();
  document.querySelector(".graph-stage").scrollBy(head.getBoundingClientRect().left - before, 0);
  document.getElementById("collapse-all").hidden = ![...state.cards.keys()].some(isOpen);
}

function fillCard(detail) {
  const { drop } = state.cards.get(detail.id);
  const drift = (detail.reasons || []).find((r) => r.kind === "diverges");
  drop.innerHTML =
    (detail.is ? renderSummary(detail.is.text) : '<div class="muted">No summary yet.</div>') +
    (drift
      ? `<div class="drift"><strong>Differs from design</strong>${drift.detail
          .split("; ")
          .map((p) => `<div>${escapeHtml(p)}</div>`)
          .join("")}</div>`
      : "") +
    `<div class="card-review">${reviewHtml(detail, { history: false })}</div>`;
  bindReview(drop.querySelector(".card-review"), detail);
}

async function toggleCard(nodeId) {
  if (isOpen(nodeId)) {
    setOpen(nodeId, false);
    if (state.selectedNodeId !== nodeId) selectNode(nodeId);
    return;
  }
  const detail = await selectNode(nodeId);
  if (!detail || !state.cards.has(nodeId)) return;
  fillCard(detail);
  setOpen(nodeId, true);
  state.cards.get(nodeId).drop.scrollIntoView({ block: "nearest", inline: "nearest" });
}

// ---------- Outline ----------

function renderLayerList() {
  const list = document.getElementById("layer-list");
  list.hidden = !state.layers;
  if (!state.layers) return;
  list.innerHTML = '<div class="pane-title">LAYERS</div>';
  const focusLayer = layerName(state.focus) ?? (state.view === "layers" ? state.layerOf.get(state.focus) : null);
  if (focusLayer) state.expanded.add(`L|${focusLayer}`);
  for (const l of state.layers.layers) {
    const id = `${LAYER}${l.name}`;
    const key = `L|${l.name}`;
    const files = l.modules.map((m) => state.rootNodes.get(m.id)).filter(Boolean);
    outlineRow(list, {
      key,
      label: `${l.name} (${l.modules.length})`,
      kind: "module",
      state: layerState(l.name),
      title: l.about,
      depth: 0,
      open: files.length > 0,
      active: state.focus === id,
      onSelect: () => showTopic(id),
    });
    if (!state.expanded.has(key)) continue;
    // Files show their path, because a layer can mix folders, minus the folders they all share.
    const paths = files.map((n) => n.path || n.label);
    let shared = paths.length > 1 ? paths[0].slice(0, paths[0].lastIndexOf("/") + 1) : "";
    while (shared && !paths.every((p) => p.startsWith(shared))) {
      shared = shared.slice(0, shared.slice(0, -1).lastIndexOf("/") + 1);
    }
    if (shared) {
      const note = document.createElement("div");
      note.className = "outline-folder";
      note.style.paddingLeft = "32px";
      note.textContent = shared;
      list.append(note);
    }
    for (const [i, n] of files.entries()) outlineNode(list, n, 1, `${key}|`, paths[i].slice(shared.length));
  }
  const entries = state.layers.entries || [];
  const waiting = entries.filter((e) => e.status === "proposed").length;
  if (entries.length) {
    const note = document.createElement("div");
    note.className = "map-summary";
    note.innerHTML = waiting
      ? `<span class="map-tag proposed">${waiting} to approve</span> of ${entries.length} map entries${
          state.session.writable ? ' <button type="button" class="link" data-approve="*">Approve all</button>' : ""
        }`
      : `Layer map: all ${entries.length} entries approved`;
    if (state.layers.unmapped?.length) note.innerHTML += ` · ${state.layers.unmapped.length} not in the map`;
    list.append(note);
    wireApproveButtons(note, () => {});
  }
}

// ---------- Layer map: proposed entries a person approves ----------

const MAP_LABEL = { ratified: "approved", proposed: "proposed", unmapped: "not in the map" };

function layerMapHtml(name) {
  const entries = (state.layers.entries || []).filter((e) => e.layer === name);
  if (!entries.length) return "";
  const rows = entries
    .map((e) => {
      const who = e.status === "ratified"
        ? `<span class="map-tag ratified">approved${e.approved_by ? ` by ${escapeHtml(e.approved_by)}` : ""}</span>`
        : `<span class="map-tag proposed">proposed · ${escapeHtml(e.confidence || "?")} confidence</span>${
            state.session.writable ? ` <button type="button" class="link" data-approve="${escapeHtml(e.path)}">Approve</button>` : ""
          }`;
      const why = e.status === "proposed" && e.evidence ? `<div class="muted">${escapeHtml(e.evidence)}</div>` : "";
      return `<li><code>${escapeHtml(e.path)}</code> <span class="muted">${escapeHtml(e.clause_id)} · ${e.files} file${e.files === 1 ? "" : "s"}</span> ${who}${why}</li>`;
    })
    .join("");
  const waiting = entries.some((e) => e.status === "proposed");
  return `<section class="card"><h3>Layer map <span>saved in .review/structure.yaml</span></h3><ul class="plain layer-files">${rows}</ul>
    <div class="muted">${
      waiting
        ? "Proposed entries are the tool's guesses. Approve them, or edit them in <code>.review/structure.yaml</code> first. Approved entries are never changed by the tool."
        : "To move a folder or file to another layer, edit its entry in <code>.review/structure.yaml</code>."
    }</div></section>`;
}

function layerBreaksHtml(name) {
  const breaks = (state.layers.rule_breaks || []).filter((b) => b.src_layer === name || b.dst_layer === name);
  if (!breaks.length) return "";
  const rows = breaks
    .map(
      (b) => `<li><strong>${escapeHtml(b.clause_id)}</strong> ${escapeHtml(b.reason)}.
        <button type="button" class="link" data-node="${escapeHtml(b.src)}">${escapeHtml(b.src)}</button> → <button type="button" class="link" data-node="${escapeHtml(b.dst)}">${escapeHtml(b.dst)}</button>
        <div class="muted">${b.approved ? "Both layers are approved, so this is a finding." : "Becomes a finding once both layers are approved."}</div></li>`
    )
    .join("");
  return `<section class="card"><h3>Layer rules broken</h3><ul class="plain layer-files">${rows}</ul></section>`;
}

/** Approve a map entry ("*" for all), then load the new map without closing anything. */
function wireApproveButtons(host, after) {
  for (const b of host.querySelectorAll("[data-approve]")) {
    b.onclick = async () => {
      b.disabled = true;
      try {
        if (vscode) {
          // The extension saves, exports and reloads the page.
          await saveInVsCode({ type: "review", kind: "approve-layer", id: b.dataset.approve, text: "" });
          return;
        }
        const res = await fetch("../layers/approve", {
          method: "POST",
          headers: { "content-type": "application/json", "x-review-surface": "1" },
          body: JSON.stringify({ path: b.dataset.approve }),
        });
        if (!res.ok) throw new Error((await res.json().catch(() => ({}))).detail || "Could not save.");
        const { root } = await loadRun();
        state.layers = await fetchJson("layers.json");
        state.layerOf = new Map(root.nodes.filter((n) => n.layer).map((n) => [n.id, n.layer]));
        renderOutline();
        renderGraph();
        after();
      } catch (err) {
        b.disabled = false;
        b.textContent = err.message || "Could not save.";
      }
    };
  }
}

function childrenOf(id) {
  return [...state.rootNodes.values()].filter((n) => n.parent === id).sort(byId);
}

/** One outline row. Rows with children have an arrow: click it to open or close the row, or
 * click the name to show that part, which also opens it. */
function outlineRow(list, { key, label: text, kind, state: st, title, depth, open, active, onSelect }) {
  const item = document.createElement("button");
  item.type = "button";
  item.className = `outline-item ${kind}${active ? " active" : ""}`;
  item.style.paddingLeft = `${4 + depth * 14}px`;
  item.title = title;
  item.dataset.key = key;
  const isOpen = state.expanded.has(key);
  if (open) item.setAttribute("aria-expanded", String(isOpen));
  const caret = document.createElement("span");
  caret.className = `outline-caret${open ? "" : " none"}`;
  caret.textContent = open ? (isOpen ? "▾" : "▸") : "";
  caret.setAttribute("aria-hidden", "true");
  const label = document.createElement("span");
  label.className = "outline-label";
  label.textContent = text;
  const badge = document.createElement("span");
  badge.className = `badge ${st}`;
  badge.textContent = BADGES[st] || "?";
  item.append(caret, label, badge);
  caret.onclick = (ev) => {
    ev.stopPropagation();
    toggleRow(key);
  };
  item.onclick = () => {
    if (open) state.expanded.add(key);
    onSelect();
  };
  item.onkeydown = (ev) => {
    if (!open) return;
    if (ev.key === "ArrowRight" && !isOpen) toggleRow(key);
    else if (ev.key === "ArrowLeft" && isOpen) toggleRow(key);
    else return;
    ev.preventDefault();
  };
  list.append(item);
}

function toggleRow(key) {
  if (state.expanded.has(key)) state.expanded.delete(key);
  else state.expanded.add(key);
  renderOutline();
  // Keep the keyboard where it was.
  const rows = document.querySelectorAll(".outline-item[aria-expanded]");
  for (const r of rows) if (r.dataset.key === key) r.focus();
}

/** A node and, if it is open, everything under it. `prefix` keeps the layer tree separate. */
function outlineNode(list, n, depth, prefix = "", label = n.label) {
  const key = `${prefix}${n.id}`;
  const kids = childrenOf(n.id);
  outlineRow(list, {
    key,
    label,
    kind: n.kind,
    state: n.state,
    title: `${n.id}: ${STATE_LABEL[n.state] || n.state}`,
    depth,
    open: kids.length > 0,
    active: state.selectedNodeId === n.id,
    onSelect: () => showTopic(n.id),
  });
  if (!state.expanded.has(key)) return;
  for (const k of kids) outlineNode(list, k, depth + 1, prefix);
}

function renderOutline() {
  // Open the rows above whatever is shown, so it can be seen in the outline.
  for (const id of [state.focus, state.selectedNodeId]) {
    for (let n = state.rootNodes.get(state.rootNodes.get(id)?.parent); n; n = state.rootNodes.get(n.parent)) {
      state.expanded.add(n.id);
    }
  }
  renderLayerList();
  const list = document.getElementById("outline-list");
  list.innerHTML = "";
  const top = [...state.rootNodes.values()].filter((n) => !state.rootNodes.has(n.parent)).sort(byId);
  for (const n of top) outlineNode(list, n, 0);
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
  renderGraph(); // restyles existing cards; nothing moves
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

// ---------- Review: accept, contest, comment (in VS Code, or served by `revsurf serve`) ----------

/** Save through the extension, which answers with { type: "saved", error? }. */
function saveInVsCode(message) {
  return new Promise((resolve, reject) => {
    const done = ({ data }) => {
      if (data.type !== "saved") return;
      window.removeEventListener("message", done);
      if (data.error) reject(new Error(data.error));
      else resolve();
    };
    window.addEventListener("message", done);
    vscode.postMessage(message);
  });
}

async function saveOnServer(nodeId, path, body) {
  const res = await fetch(`../nodes/${encodeURIComponent(nodeId)}/${path}`, {
    method: "POST",
    headers: { "content-type": "application/json", "x-review-surface": "1" },
    body: JSON.stringify(body),
  });
  if (res.ok) return;
  const reply = await res.json().catch(() => ({}));
  throw new Error(typeof reply.detail === "string" ? reply.detail : "Could not save.");
}

const FEEDBACK_LABEL = { accept: "accepted this", contest: "contested this", comment: "commented" };

function feedbackHtml(detail) {
  return (detail.feedback || [])
    .map((f) => {
      const old = f.content_hash !== detail.content_hash;
      return `<li class="${escapeHtml(f.kind)}"><strong>${escapeHtml(f.author)}</strong> ${
        FEEDBACK_LABEL[f.kind] || escapeHtml(f.kind)
      } <span class="muted">${escapeHtml(f.created_at.slice(0, 10))}${
        old ? " · on an earlier version" : ""
      }</span>${f.text ? `<div class="said">${escapeHtml(f.text)}</div>` : ""}</li>`;
    })
    .reverse()
    .join("");
}

function reviewHtml(detail, { history }) {
  const items = history ? feedbackHtml(detail) : "";
  if (!state.session.writable && !items) return "";
  const acc = detail.acceptance;
  const accepted = Boolean(acc && !acc.contested && acc.accepted_hash === detail.content_hash);
  const note =
    accepted && detail.state !== "accepted"
      ? '<div class="muted">Accepted, but it still has open findings.</div>'
      : "";
  const controls = state.session.writable
    ? `<div class="review-actions">
        <button type="button" data-act="accept" ${accepted ? "disabled" : ""}>${accepted ? "Accepted ✓" : "Accept"}</button>
        <button type="button" data-act="contest">Contest</button>
        <button type="button" data-act="comment">Comment</button>
      </div>
      <form class="review-form" hidden>
        <label><span></span><textarea rows="3" maxlength="2000" required></textarea></label>
        <div class="review-actions">
          <button type="submit" class="primary">Save</button>
          <button type="button" data-act="cancel">Cancel</button>
          <span class="muted">as ${escapeHtml(state.session.reviewer)}</span>
        </div>
      </form>
      <div class="review-error bad" role="alert"></div>`
    : "";
  return controls + note + (items ? `<ul class="feedback">${items}</ul>` : "");
}

function bindReview(host, detail) {
  const form = host.querySelector(".review-form");
  if (!form) return;
  const error = host.querySelector(".review-error");
  const box = form.querySelector("textarea");
  const main = host.querySelector(".review-actions");
  let kind = null;

  const send = async (act, text = "") => {
    const buttons = host.querySelectorAll(".review-actions button");
    const wasDisabled = [...buttons].map((b) => b.disabled);
    buttons.forEach((b) => (b.disabled = true));
    error.textContent = "";
    try {
      const hash = detail.content_hash;
      if (vscode) await saveInVsCode({ type: "review", kind: act, id: detail.id, hash, text });
      else if (act === "contest") await saveOnServer(detail.id, "contest", { hash, reason: text });
      else if (act === "comment") await saveOnServer(detail.id, "comments", { hash, text });
      else await saveOnServer(detail.id, "accept", { hash });
      await reloadAfterReview(detail.id);
    } catch (err) {
      error.textContent = err instanceof TypeError ? "Could not reach the local server." : err.message;
      buttons.forEach((b, i) => (b.disabled = wasDisabled[i]));
    }
  };
  const openForm = (next) => {
    kind = next;
    form.querySelector("label span").textContent =
      next === "contest" ? "What do you disagree with?" : "Comment";
    main.hidden = true;
    form.hidden = false;
    box.focus();
  };
  const closeForm = () => {
    form.hidden = true;
    main.hidden = false;
    error.textContent = "";
  };
  main.querySelector('[data-act="accept"]').onclick = () => send("accept");
  main.querySelector('[data-act="contest"]').onclick = () => openForm("contest");
  main.querySelector('[data-act="comment"]').onclick = () => openForm("comment");
  form.querySelector('[data-act="cancel"]').onclick = closeForm;
  form.onkeydown = (ev) => {
    if (ev.key !== "Escape") return;
    ev.stopPropagation(); // close the form, not the whole card
    closeForm();
  };
  form.onsubmit = (ev) => {
    ev.preventDefault();
    const text = box.value.trim();
    if (text) send(kind, text);
  };
}

async function reloadAfterReview(nodeId) {
  state.graph = (await loadRun()).root;
  const detail = await selectNode(nodeId); // same cards, so open ones stay open
  if (detail && isOpen(nodeId)) fillCard(detail);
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
  if (state.selectedNodeId !== nodeId) return null; // a newer click won

  const reasons = (detail.reasons || []).filter((r) => r.kind !== "accepted");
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
          : a.role === "developer"
            ? "<br/>No tools used"
            : "") +
        // The summary is already shown under "Is".
        (a.output && a.role !== "blind_summary"
          ? `<details><summary>Reply</summary><pre class="trace-reply">${escapeHtml(a.output)}</pre></details>`
          : "") +
        `</div>`
    )
    .join("");
  const place =
    isPackage || detail.kind === "module"
      ? detail.path
      : `${detail.path}:${detail.span[0]}-${detail.span[1]}`;

  const review = reviewHtml(detail, { history: true });
  const layer = state.layerOf.get(detail.id);
  const why = state.layers?.layers
    .flatMap((l) => l.modules)
    .find((m) => m.id === moduleOf(detail.id))?.reason;
  const layerLine = layer
    ? `<div class="meta">Layer: <button type="button" class="link" data-layer="${escapeHtml(layer)}">${escapeHtml(layer)}</button>${why ? ` · ${escapeHtml(why)}` : ""}</div>`
    : "";

  pane.className = "";
  pane.innerHTML = `
    <header class="node-head">
      <div class="node-kind">${isPackage ? "package" : escapeHtml(detail.kind)}</div>
      <h2>${escapeHtml(detail.label.split(/[.:]/).pop())}</h2>
      <div class="meta">${escapeHtml(place)}</div>
      ${layerLine}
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
    ${review ? `<section class="card" id="review-card"><h3>Review</h3>${review}</section>` : ""}
    ${isContainer ? "" : `<section class="card"><h3>Tests</h3>${testsHtml(cov)}</section>`}
    ${traces ? `<details class="card"><summary>AI call details</summary>${traces}</details>` : ""}
  `;
  document.querySelector(".inspector-pane").scrollTop = 0;
  for (const b of pane.querySelectorAll("[data-node]")) b.onclick = () => openLinked(b.dataset.node);
  for (const b of pane.querySelectorAll("[data-layer]")) b.onclick = () => showTopic(`${LAYER}${b.dataset.layer}`);
  if (review) bindReview(document.getElementById("review-card"), detail);
  if (scopeGraph) {
    const card = document.getElementById("connections-card");
    card.hidden = !renderConnections(card, nodeId, scopeGraph);
  }
  return detail;
}

function showGraph() {
  buildGraph();
  document.getElementById("collapse-all").hidden = true;
  renderOutline();
  renderGraph();
}

function renderRunInfo(run, root) {
  document.getElementById("run-meta").textContent = Object.entries(run.state_counts || {})
    .map(([s, count]) => `${count} ${(STATE_LABEL[s] || s).toLowerCase()}`)
    .join(" · ");
  const present = new Set(root.nodes.map((n) => n.state));
  document.getElementById("legend").innerHTML =
    Object.keys(BADGES)
      .filter((s) => present.has(s))
      .map((s) => `<span><b class="badge ${s}">${BADGES[s]}</b> ${STATE_LABEL[s]}</span>`)
      .join("") +
    "<span>— calls</span><span>┄ imports</span><span class=\"hint\">Click a card to see what it does</span>";
}

// A published site can hold several projects, listed in projects.json. ?project= picks one.
async function chooseProject() {
  if (vscode || document.body.dataset.base) return;
  const res = await fetch("../projects.json").catch(() => null);
  const projects = res?.ok ? await res.json() : [];
  if (!projects.length) return;
  const wanted = new URLSearchParams(window.location.search).get("project");
  const current = projects.find((p) => p.id === wanted) ?? projects[0];
  state.dataBase = `../data/${current.id}`;
  document.title = `${current.title} — The Review Surface`;
  const select = document.getElementById("project");
  select.replaceChildren(...projects.map((p) => new Option(p.title, p.id, false, p === current)));
  select.onchange = () => {
    window.location.search = new URLSearchParams({ project: select.value });
  };
  select.hidden = false;
}

async function loadRun() {
  const run = await fetchJson("runs/latest.json"); // first: the server refreshes its data here
  const [root, nodeIndex] = await Promise.all([
    fetchJson("graph/root.json"),
    fetchJson("nodes/index.json"),
  ]);
  Object.assign(state, { run, nodeIndex });
  state.rootNodes = new Map(root.nodes.map((n) => [n.id, n]));
  renderRunInfo(run, root);
  return { run, root };
}

async function init() {
  document.getElementById("theme-toggle").onclick = () => {
    const cur = document.documentElement.getAttribute("data-theme");
    document.documentElement.setAttribute("data-theme", cur === "dark" ? "light" : "dark");
  };

  if (vscode) {
    document.getElementById("help-link").onclick = (ev) => {
      ev.preventDefault();
      vscode.postMessage({ type: "help" });
    };
    // Something was reviewed from the outline: show it without closing any open cards.
    window.addEventListener("message", ({ data }) => {
      if (data.type === "changed" && state.selectedNodeId) reloadAfterReview(state.selectedNodeId);
    });
  }

  await chooseProject();
  const { run, root } = await loadRun();
  state.layers = await fetchJson("layers.json").catch(() => null);
  state.layerOf = new Map(root.nodes.filter((n) => n.layer).map((n) => [n.id, n.layer]));
  if (!state.layerOf.size) state.layers = null; // results from before layers existed
  // Layers say more than folders once a project has more than one.
  state.view = state.layers?.layers.length > 1 ? "layers" : "folders";
  for (const b of document.querySelectorAll("#view-switch button")) {
    b.onclick = () => {
      state.view = b.dataset.view;
      showTopic(null);
    };
  }
  state.overlaysRegistry = await fetchJson("overlays/index.json");
  state.session = vscode
    ? { writable: true, reviewer: document.body.dataset.reviewer }
    : await fetchJson("session.json").catch(() => state.session);
  state.agents = await fetchJson(`runs/${run.run_id}/agents.json`).catch(() => []);

  const runLink = run.actions_run_url
    ? ` · <a href="${escapeHtml(run.actions_run_url)}" target="_blank" rel="noopener">Actions run</a>`
    : "";
  document.getElementById("footer-info").innerHTML =
    `Run <code>${escapeHtml(run.run_id)}</code> · commit <code>${escapeHtml(run.commit_sha)}</code>` +
    ` · design <code>${escapeHtml(run.design_version)}</code> · ${escapeHtml(run.started_at)}${runLink}`;

  document.getElementById("collapse-all").onclick = () =>
    [...state.cards.keys()].filter(isOpen).forEach((id) => setOpen(id, false));
  setUpZoom();
  setUpPanning();
  // Redraw lines whenever a card opens, a form appears or the window changes size.
  setUpInspectorWidth();
  new ResizeObserver(redraw).observe(document.getElementById("graph-columns"));

  renderOverlayToggles();
  state.graph = root;
  showGraph();
  if (state.view === "layers" && state.layers) fitWidth(0.6);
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
