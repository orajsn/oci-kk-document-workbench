"use strict";

const $ = id => document.getElementById(id);
const decisions = {
  ready: ["Auto-matched", "ready"],
  review: ["Needs review", "review"],
  corrected: ["Corrected", "ready"],
  followup: ["Follow-up", "review"]
};
const labels = {
  supported: "Supported", unclear: "Unclear", conflict: "Readings differ",
  reviewed: "Reviewed", match: "Match", different: "Mismatch",
  incomplete: "Incomplete", legacy: "Legacy format", unbound: "Check member",
  consistent: "Consistent", invalid: "Invalid NIK", unknown: "Unchecked"
};
const sources = { photo: "KK evidence", ktp: "KTP vs KK", application: "Application vs KK" };
let items = [];

function element(tag, text, className) {
  const node = document.createElement(tag);
  if (text != null) node.textContent = text;
  if (className) node.className = className;
  return node;
}

function resultRow(item) {
  const row = element("tr");
  row.dataset.action = item.state;
  const ref = element("th");
  ref.scope = "row";
  const link = element("a", item.ref);
  link.href = "/cross?case=" + encodeURIComponent(item.ref);
  ref.append(link);
  row.append(ref);

  for (const [key, title] of Object.entries(sources)) {
    const code = item.checks[key];
    const cell = element("td", null, "check");
    cell.dataset.label = title;
    cell.dataset.check = code;
    cell.append(element("span", labels[code] || "Unchecked"));
    row.append(cell);
  }

  const [label, status] = decisions[item.state] || ["Unchecked", "review"];
  const outcome = element("td", null, "outcome");
  const badge = element("span", label, "tag");
  badge.dataset.status = status;
  outcome.append(badge);
  const reason = element("td", null, "note");
  const code = item.checks.consistency;
  const consistency = code === "conflict" ? "Inconsistent" : labels[code] || "Unchecked";
  reason.append(element("span", item.reason), element("small", "NIK vs birth date · " + consistency));
  row.append(outcome, reason);
  return row;
}

function renderRows() {
  const filter = $("filter").value;
  const visible = items.filter(item => !filter || item.state === filter);
  $("count").textContent = visible.length + " of " + items.length + " applications";
  $("rows").replaceChildren(...visible.map(resultRow));
}

async function refresh() {
  $("refresh").disabled = true;
  $("notice").textContent = "Loading results…";
  $("empty").hidden = $("results").hidden = true;
  try {
    const response = await fetch("/api/cross", { cache: "no-store", signal: AbortSignal.timeout(30000) });
    if (!response.ok || response.redirected) throw Error("Unconfirmed results");
    const batch = await response.json();
    if (!batch.simulated || !Array.isArray(batch.items) ||
        (batch.items.length && batch.items.length !== batch.count)) {
      throw Error("Incomplete results");
    }
    items = batch.items;
    $("batch-label").textContent = batch.batch + " · " + (batch.storage || "Practice");
    $("summary").replaceChildren();
    for (const [state, [title]] of Object.entries(decisions)) {
      const card = element("div");
      const count = items.filter(item => item.state === state).length;
      card.append(element("span", title), element("strong", count));
      $("summary").append(card);
    }
    renderRows();
    $("empty").hidden = items.length > 0;
    $("results").hidden = items.length === 0;
    $("notice").textContent = "";
  } catch {
    $("notice").textContent = "Results are unavailable. Check your connection, then select Refresh.";
  } finally {
    $("refresh").disabled = false;
  }
}

for (const [value, [title]] of Object.entries(decisions)) {
  $("filter").add(new Option(title, value));
}
$("filter").onchange = renderRows;
$("refresh").onclick = refresh;
refresh();
