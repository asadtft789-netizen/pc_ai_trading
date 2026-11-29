"use strict";

const el = (tag, text) => {
  const node = document.createElement(tag);
  node.textContent = text;
  return node;
};

function stats(id, entries) {
  const rows = entries.map(([name, value]) => {
    const row = el("div", "");
    row.append(el("dt", name), el("dd", value ?? "Unavailable"));
    return row;
  });
  document.getElementById(id).replaceChildren(...rows);
}

function list(id, items, empty) {
  const rows = items.map(([primary, secondary]) => {
    const row = el("li", primary);
    if (secondary) row.append(el("small", secondary));
    return row;
  });
  document.getElementById(id).replaceChildren(...(rows.length ? rows : [el("li", empty)]));
}

const mib = (bytes) => bytes == null ? null : `${(bytes / 1048576).toFixed(2)} MiB`;

async function load() {
  const status = document.getElementById("status");
  try {
    const response = await fetch("/status.json", {cache: "no-store"});
    if (!response.ok) throw new Error("projection unavailable");
    const view = await response.json();
    const memory = view.resources;
    status.className = "";
    status.textContent = `Fixture tick ${view.checkpoint} of ${view.steps} · ${view.learning_sequence} learning receipts · Learning ${view.learning_health}`;
    stats("outcomes", [
      ["Terminal experiments", view.counts.terminal_jobs], ["Supports on this fixture", view.outcomes.supports ?? 0],
      ["Challenges on this fixture", view.outcomes.challenges ?? 0], ["Inconclusive", view.outcomes.unknown ?? 0],
    ]);
    stats("resources", [
      ["Peak worker RSS", mib(memory.peak_rss_kib == null ? null : memory.peak_rss_kib * 1024)],
      ["Store and journals", mib(memory.store_bytes)], ["CPU seconds this tick", memory.cpu_seconds],
      ["Terminal jobs per minute", memory.jobs_per_minute], ["CPU affinity", memory.allowed_cpus],
      ["Cached feature panel", mib(memory.cached_panel_bytes)],
    ]);
    list("features", view.features.map(item => [item.feature, `${item.recent_experiments} recent experiments`]), "No registered feature use yet.");
    list("hypotheses", view.hypotheses.map(item => [item.subject, `${item.reason} · ${item.retest}`]), "No open hypotheses recorded.");
    list("experiments", view.experiments.map(item => [
      item.hypothesis ?? item.id,
      [item.state, item.direction, item.reason, item.uncertainty].filter(Boolean).join(" · "),
    ]), "No experiments registered.");
  } catch {
    status.className = "error";
    status.textContent = "Current projection unavailable. The last displayed measurements may be stale.";
  }
}

load();
setInterval(load, 8000);
