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

const state = {
  dataBase: "../data",
  run: null,
  graph: null,
  nodeIndex: {},
  positions: new Map(), // stable layout positions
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

function computeStableLayout(graph) {
  // Deterministic layered column layout grouped by top-level package and kind.
  const nodes = [...graph.nodes].sort((a, b) => a.id.localeCompare(b.id));
  const pkgs = [...new Set(nodes.map((n) => n.id.split(".")[0].split(":")[0]))].sort();
  const pos = new Map();

  const colWidth = 340;
  const rowHeight = 68;
  const startX = 70;
  const startY = 60;

  pkgs.forEach((pkg, pkgIdx) => {
    const group = nodes.filter((n) => n.id.split(".")[0].split(":")[0] === pkg);
    const modules = group.filter((n) => n.kind === "module");
    const funcs = group.filter((n) => n.kind !== "module");
    const baseX = startX + pkgIdx * colWidth;

    modules.forEach((n, i) => {
      pos.set(n.id, { x: baseX, y: startY + i * rowHeight, w: 145, h: 42 });
    });
    funcs.forEach((n, i) => {
      pos.set(n.id, { x: baseX + 165, y: startY + i * rowHeight, w: 150, h: 42 });
    });
  });
  return pos;
}

function renderOutline() {
  const list = document.getElementById("outline-list");
  list.innerHTML = "";
  const sorted = [...state.graph.nodes].sort((a, b) => a.id.localeCompare(b.id));
  for (const n of sorted) {
    const item = document.createElement("div");
    const depth = n.kind === "module" ? (n.id.includes(".") ? 1 : 0) : 2;
    item.className = `outline-item depth-${depth}${state.selectedNodeId === n.id ? " active" : ""}`;
    const label = document.createElement("span");
    label.textContent = n.kind === "module" ? n.id : n.label;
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
    if (data.run_id !== state.graph.run_id) {
      console.warn("Overlay run_id mismatch; refetching graph.");
      state.graph = await fetchJson("graph/root.json");
    }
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

function renderGraph() {
  const svg = document.getElementById("graph-svg");
  svg.innerHTML = "";

  // Compute canvas dimensions from fixed node positions.
  let maxX = 820;
  let maxY = 480;
  for (const p of state.positions.values()) {
    maxX = Math.max(maxX, p.x + p.w + 80);
    maxY = Math.max(maxY, p.y + p.h + 80);
  }
  svg.setAttribute("width", String(maxX));
  svg.setAttribute("height", String(maxY));

  // Arrow marker
  const defs = svgEl("defs");
  const marker = svgEl("marker", {
    id: "arrow",
    viewBox: "0 0 10 10",
    refX: "8",
    refY: "5",
    markerWidth: "6",
    markerHeight: "6",
    orient: "auto-start-reverse",
  });
  marker.append(svgEl("path", { d: "M 0 0 L 10 5 L 0 10 z", fill: "var(--rs-muted)" }));
  defs.append(marker);
  svg.append(defs);

  // Active edge overlays
  const cycleEdges = new Set();
  const layerEdges = new Set();
  const dupEdges = [];
  if (state.activeOverlays.includes("cycles")) {
    const ov = state.overlayData.get("cycles");
    for (const e of ov?.edges || []) cycleEdges.add(`${e.src}->${e.dst}`);
  }
  if (state.activeOverlays.includes("layers")) {
    const ov = state.overlayData.get("layers");
    for (const e of ov?.edges || []) layerEdges.add(`${e.src}->${e.dst}`);
  }
  if (state.activeOverlays.includes("duplicates")) {
    const ov = state.overlayData.get("duplicates");
    for (const e of ov?.edges || []) dupEdges.push(e);
  }

  // Draw base edges (calls + imports)
  for (const e of state.graph.edges) {
    if (e.kind === "contains") continue;
    const sp = state.positions.get(e.src);
    const dp = state.positions.get(e.dst);
    if (!sp || !dp) continue;
    const key = `${e.src}->${e.dst}`;
    const isCycle = cycleEdges.has(key);
    const isLayer = layerEdges.has(key);

    const line = svgEl("line", {
      x1: sp.x + sp.w / 2,
      y1: sp.y + sp.h / 2,
      x2: dp.x + dp.w / 2,
      y2: dp.y + dp.h / 2,
      stroke: isCycle || isLayer ? "var(--rs-needs-correction)" : "var(--rs-border)",
      "stroke-width": isCycle || isLayer ? 2.8 : 1.4,
      "stroke-dasharray": isLayer ? "6 4" : e.kind === "imports" ? "3 3" : "none",
      "marker-end": "url(#arrow)",
    });
    svg.append(line);
  }

  // Draw near-duplicate linking edges
  for (const d of dupEdges) {
    const sp = state.positions.get(d.src);
    const dp = state.positions.get(d.dst);
    if (!sp || !dp) continue;
    svg.append(
      svgEl("line", {
        x1: sp.x + sp.w / 2,
        y1: sp.y + sp.h / 2,
        x2: dp.x + dp.w / 2,
        y2: dp.y + dp.h / 2,
        stroke: "var(--rs-contested)",
        "stroke-width": 2.4,
        "stroke-dasharray": "4 4",
      })
    );
  }

  // Active numeric overlays (one channel per overlay)
  const complexityVals = state.activeOverlays.includes("complexity")
    ? state.overlayData.get("complexity")?.values || {}
    : null;
  const couplingVals = state.activeOverlays.includes("coupling")
    ? state.overlayData.get("coupling")?.values || {}
    : null;
  const cohesionVals = state.activeOverlays.includes("cohesion")
    ? state.overlayData.get("cohesion")?.values || {}
    : null;
  const hotspotVals = state.activeOverlays.includes("hotspots")
    ? state.overlayData.get("hotspots")?.values || {}
    : null;

  // Draw nodes at stable positions
  for (const n of state.graph.nodes) {
    const p = state.positions.get(n.id);
    if (!p) continue;
    const style = STATE_CSS[n.state] || STATE_CSS.unverified;
    const cc = complexityVals ? Number(complexityVals[n.id] || 1) : 1;
    const scalePad = complexityVals ? Math.min(18, cc * 1.6) : 0;
    const strokeW = couplingVals ? Math.min(6, 1.5 + Number(couplingVals[n.id] || 0) * 0.7) : 2;
    const fillOpacity = cohesionVals ? Math.max(0.28, Number(cohesionVals[n.id] || 1)) : 1;
    const isHot = hotspotVals && Number(hotspotVals[n.id] || 0) >= 6;
    const isSelected = state.selectedNodeId === n.id;

    const g = svgEl("g", { style: "cursor:pointer" });
    g.onclick = () => selectNode(n.id);

    if (isHot) {
      g.append(
        svgEl("rect", {
          x: p.x - scalePad / 2 - 5,
          y: p.y - scalePad / 2 - 5,
          width: p.w + scalePad + 10,
          height: p.h + scalePad + 10,
          rx: 12,
          fill: "none",
          stroke: "var(--rs-unverified)",
          "stroke-width": 2,
          opacity: 0.45,
        })
      );
    }

    g.append(
      svgEl("rect", {
        x: p.x - scalePad / 2,
        y: p.y - scalePad / 2,
        width: p.w + scalePad,
        height: p.h + scalePad,
        rx: 8,
        fill: style.fill,
        "fill-opacity": fillOpacity,
        stroke: isSelected ? "var(--rs-fg)" : style.stroke,
        "stroke-width": isSelected ? strokeW + 1.2 : strokeW,
      })
    );

    const text = svgEl("text", {
      x: p.x + p.w / 2,
      y: p.y + p.h / 2 - 2,
      "text-anchor": "middle",
      "font-size": 11.5,
      "font-weight": 600,
      fill: "var(--rs-fg)",
    });
    text.textContent = n.kind === "module" ? n.id : n.label;
    g.append(text);

    const sub = svgEl("text", {
      x: p.x + p.w / 2,
      y: p.y + p.h / 2 + 13,
      "text-anchor": "middle",
      "font-size": 10,
      fill: style.stroke,
    });
    sub.textContent = complexityVals
      ? `${BADGES[n.state] || "?"} ${n.state} · cc ${cc}`
      : `${BADGES[n.state] || "?"} ${n.state}`;
    g.append(sub);

    svg.append(g);
  }
}

async function selectNode(nodeId) {
  state.selectedNodeId = nodeId;
  renderOutline();
  renderGraph();

  const pane = document.getElementById("inspector-content");
  const rel = state.nodeIndex[nodeId] || `nodes/${safeFilename(nodeId)}.json`;
  const detail = await fetchJson(rel);

  const reasonsHtml = (detail.reasons || [])
    .map(
      (r) =>
        `<div class="reason-pill"><strong>${r.kind}</strong>${
          r.clause_id ? ` [${r.clause_id}]` : ""
        }: ${r.detail}</div>`
    )
    .join("");

  const hasDiverge = (detail.reasons || []).some((r) => r.kind === "diverges");
  const accCov = detail.coverage?.acceptance || { passing: 0, failing: 0 };
  const devCov = detail.coverage?.developer || { passing: 0, failing: 0 };

  const nodeTraces = state.agents.filter((a) => a.task_node_id === nodeId);
  const tracesHtml = nodeTraces
    .map(
      (ar) =>
        `<div class="trace-item"><strong>${ar.role}</strong> (${ar.model})<br/>` +
        `tokens: in=${ar.input_tokens}, cache_read=${ar.cache_read_tokens}, cost=$${ar.cost.toFixed(
          5
        )}<br/>` +
        `tools: ${(ar.tool_calls || []).map((t) => `${t.tool}→${t.result_ref}`).join(", ") || "none"}` +
        `</div>`
    )
    .join("");

  pane.className = "";
  pane.innerHTML = `
    <div class="card">
      <h3>Node</h3>
      <div class="mono"><strong>${detail.id}</strong></div>
      <div style="margin-top:4px;">
        <span class="badge ${detail.state}">${BADGES[detail.state] || "?"}</span>
        <strong>${detail.state}</strong>
        <span class="meta"> · ${detail.path}:${detail.span[0]}-${detail.span[1]}</span>
      </div>
      <div class="mono" style="margin-top:4px; color: var(--rs-muted);">${detail.content_hash.slice(0, 22)}…</div>
    </div>

    <div class="card ${hasDiverge ? "diverges" : ""}">
      <h3>IS (blind summary)</h3>
      <div>${detail.is ? detail.is.text : "<em>No blind summary generated for this node kind.</em>"}</div>
    </div>

    <div class="card ${hasDiverge ? "diverges" : ""}">
      <h3>OUGHT (ratified design)</h3>
      <div>${detail.ought ? detail.ought.text : "<em>No ratified design statement attached.</em>"}</div>
      ${
        detail.ought?.ratified_by?.length
          ? `<div class="meta" style="margin-top:4px;">v${detail.ought.design_version.replace(/^v/, "")} · ratified by ${detail.ought.ratified_by.join(", ")}</div>`
          : ""
      }
    </div>

    <div class="card">
      <h3>Checked (coverage)</h3>
      <div>Acceptance (blind QA): <strong>${accCov.passing}</strong> pass / <strong>${accCov.failing}</strong> fail</div>
      <div>Developer tests: <strong>${devCov.passing}</strong> pass / <strong>${devCov.failing}</strong> fail</div>
    </div>

    ${reasonsHtml ? `<div class="card"><h3>Findings</h3>${reasonsHtml}</div>` : ""}
    ${tracesHtml ? `<div class="card"><h3>Agent Traces</h3>${tracesHtml}</div>` : ""}
  `;
}

async function init() {
  if (window.matchMedia && window.matchMedia("(prefers-color-scheme: dark)").matches) {
    document.documentElement.setAttribute("data-theme", "dark");
  }
  document.getElementById("theme-toggle").onclick = () => {
    const cur = document.documentElement.getAttribute("data-theme");
    document.documentElement.setAttribute("data-theme", cur === "dark" ? "light" : "dark");
  };

  state.run = await fetchJson("runs/latest.json");
  state.graph = await fetchJson("graph/root.json");
  state.nodeIndex = await fetchJson("nodes/index.json");
  state.overlaysRegistry = await fetchJson("overlays/index.json");
  try {
    state.agents = await fetchJson(`runs/${state.run.run_id}/agents.json`);
  } catch {
    state.agents = [];
  }

  document.getElementById(
    "run-meta"
  ).textContent = `Run ${state.run.run_id} · commit ${state.run.commit_sha} · design ${state.run.design_version}`;

  const footer = document.getElementById("footer-info");
  const runLink = state.run.actions_run_url
    ? ` · <a href="${state.run.actions_run_url}" target="_blank" rel="noopener">Actions run</a>`
    : "";
  footer.innerHTML = `Commit <code>${state.run.commit_sha}</code> · Run time <code>${state.run.started_at}</code>${runLink}`;

  const scopeSel = document.getElementById("scope-select");
  const topScopes = [...new Set(state.graph.nodes.map((n) => n.id.split(".")[0].split(":")[0]))].sort();
  for (const s of topScopes) {
    const opt = document.createElement("option");
    opt.value = s;
    opt.textContent = s;
    scopeSel.append(opt);
  }
  scopeSel.onchange = async () => {
    state.graph = await fetchJson(`graph/${safeFilename(scopeSel.value)}.json`);
    state.positions = computeStableLayout(state.graph);
    renderOutline();
    renderGraph();
  };

  state.positions = computeStableLayout(state.graph);
  renderOverlayToggles();
  renderOutline();
  renderGraph();

  // Auto-select the headline row-two drift node if present.
  if (state.nodeIndex["billing.retry:with_backoff"]) {
    selectNode("billing.retry:with_backoff");
  }
}

init().catch((err) => {
  document.getElementById("run-meta").textContent = `Error: ${err.message}`;
  console.error(err);
});
