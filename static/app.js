let comparison = null;

const form = document.querySelector("#compare-form");
const message = document.querySelector("#message");
const resultsSection = document.querySelector("#results-section");
const filter = document.querySelector("#status-filter");
const divisionSelect = document.querySelector("#division-select");

fetch("/auth/me")
  .then((response) => {
    if (!response.ok) throw new Error("Session expired");
    return response.json();
  })
  .then((user) => { document.querySelector("#current-user").textContent = user.username; })
  .catch(() => { window.location.replace("/login"); });

document.querySelector("#logout-button").addEventListener("click", async () => {
  await fetch("/logout", { method: "POST" });
  window.location.replace("/login");
});

for (const [inputId, labelId] of [["report-a", "name-a"], ["report-b", "name-b"]]) {
  document.getElementById(inputId).addEventListener("change", async (event) => {
    document.getElementById(labelId).textContent = event.target.files[0]?.name || "Choose report file";
    resultsSection.classList.add("hidden");
    if (inputId === "report-a") await loadDivisions(event.target.files[0]);
  });
}

async function loadDivisions(file) {
  divisionSelect.disabled = true;
  divisionSelect.innerHTML = '<option value="">Loading divisions…</option>';
  if (!file) {
    divisionSelect.innerHTML = '<option value="">Upload EK HR report first</option>';
    return;
  }
  const data = new FormData();
  data.append("report_a", file);
  try {
    const response = await fetch("/divisions", { method: "POST", body: data });
    const result = await response.json();
    if (!response.ok) throw new Error(result.error || "Could not read EK HR divisions.");
    divisionSelect.innerHTML = '<option value="">Choose a division…</option><option value="__ALL__">All divisions</option>' + result.divisions.map((division) => `<option value="${escapeHtml(division)}">${escapeHtml(division)}</option>`).join("");
    divisionSelect.disabled = result.divisions.length === 0;
    message.textContent = `${result.divisions.length} divisions loaded from the EK HR report.`;
    message.className = "message info";
  } catch (error) {
    divisionSelect.innerHTML = '<option value="">Could not load divisions</option>';
    message.textContent = error instanceof TypeError && error.message === "Failed to fetch"
      ? "Cannot reach the local app server. Run python server.py in the hr-report-checker folder, refresh this page, and select the EK HR file again."
      : error.message;
    message.className = "message error";
  }
}

form.addEventListener("submit", async (event) => {
  event.preventDefault();
  const button = document.querySelector("#compare-button");
  if (!divisionSelect.value) {
    message.textContent = "Choose a division before comparing.";
    message.className = "message error";
    return;
  }
  button.disabled = true;
  button.querySelector("span:first-child").textContent = "Comparing reports…";
  message.textContent = "Reading the weekly reports and matching employee/date records.";
  message.className = "message info";
  resultsSection.classList.add("hidden");
  try {
    const payload = new FormData(form);
    payload.append("division", divisionSelect.value);
    const response = await fetch("/compare", { method: "POST", body: payload });
    const result = await response.json();
    if (!response.ok) throw new Error(result.error || "Could not compare these reports.");
    comparison = result;
    renderResults();
    resultsSection.classList.remove("hidden");
    await refreshHistory();
    message.textContent = "Comparison complete.";
    message.className = "message success";
  } catch (error) {
    message.textContent = error.message;
    message.className = "message error";
  } finally {
    button.disabled = false;
    button.querySelector("span:first-child").textContent = "Compare attendance";
  }
});

filter.addEventListener("change", renderTable);
document.querySelector("#export-button").addEventListener("click", exportFlags);
document.querySelector("#refresh-history").addEventListener("click", refreshHistory);
refreshHistory();

async function refreshHistory() {
  const list = document.querySelector("#history-list");
  try {
    const response = await fetch("/history");
    const result = await response.json();
    if (!response.ok) throw new Error(result.error || "Could not load saved comparisons.");
    if (!result.comparisons.length) {
      list.innerHTML = '<p class="history-empty">No comparisons saved yet.</p>';
      return;
    }
    list.innerHTML = result.comparisons.map((run) => `
      <article class="history-card">
        <div class="history-main">
          <div class="history-topline"><strong>${escapeHtml(run.division === "__ALL__" ? "All divisions" : run.division)}</strong><time>${escapeHtml(new Date(run.savedAt).toLocaleString())}</time></div>
          <div class="history-files"><span>${escapeHtml(run.ekName)}</span><span>${escapeHtml(run.saviourName)}</span></div>
          <div class="history-stats">${Number(run.summary?.checkedEmployeeDates || 0).toLocaleString()} employee/date pairs · ${Number(run.summary?.flaggedRecords || 0).toLocaleString()} flagged · saved by ${escapeHtml(run.createdBy || "unknown")}</div>
        </div>
        <div class="history-actions">
          <button class="secondary-button" type="button" data-open-history="${run.id}">View results</button>
          <a href="/history/${run.id}/report/ek_hr">EK HR file</a>
          <a href="/history/${run.id}/report/saviour">Saviour file</a>
        </div>
      </article>`).join("");
    list.querySelectorAll("[data-open-history]").forEach((button) => {
      button.addEventListener("click", () => openHistory(button.dataset.openHistory));
    });
  } catch (error) {
    list.innerHTML = `<p class="history-empty error-text">${escapeHtml(error.message)}</p>`;
  }
}

async function openHistory(runId) {
  const message = document.querySelector("#message");
  message.textContent = "Loading saved comparison…";
  message.className = "message info";
  try {
    const response = await fetch(`/history/${encodeURIComponent(runId)}`);
    const saved = await response.json();
    if (!response.ok) throw new Error(saved.error || "Could not load this saved comparison.");
    comparison = saved;
    renderResults();
    resultsSection.classList.remove("hidden");
    message.textContent = "Saved comparison loaded.";
    message.className = "message success";
    resultsSection.scrollIntoView({ behavior: "smooth", block: "start" });
  } catch (error) {
    message.textContent = error.message;
    message.className = "message error";
  }
}

function renderResults() {
  const { summary, reports } = comparison;
  const statusCounts = summary.statuses || {};
  const flagged = summary.flaggedRecords;
  document.querySelector("#report-names").textContent = `${reports.ekHr}  ·  ${reports.saviour}`;
  const cards = [
    ["Employee/date pairs", summary.checkedEmployeeDates],
    ["Flagged for review", flagged],
    ["Employees in selected division", summary.ekEmployeesInDivision],
  ];
  document.querySelector("#summary-cards").innerHTML = cards.map(([label, value]) => `
    <article class="metric-card"><span>${escapeHtml(label)}</span><strong>${Number(value).toLocaleString()}</strong></article>`).join("") + `
    <article class="metric-card"><span id="selected-result-label"></span><strong id="selected-result-value"></strong></article>`;

  const note = document.querySelector("#scope-note");
  note.textContent = `Division: ${summary.division}. Saviour has no Division field, so its rows were limited to employee IDs listed in this EK HR division. ${summary.saviourEmployeesOutsideDivision} Saviour employee ID(s) outside this division were excluded.`;
  note.classList.remove("hidden");
  renderTable();
}

function renderTable() {
  if (!comparison) return;
  const mode = filter.value;
  let selectedLabel;
  let selectedCount;
  if (mode === "flagged") {
    selectedLabel = "Flagged records";
    selectedCount = comparison.summary.flaggedRecords;
  } else if (mode === "all") {
    selectedLabel = "All comparison results";
    selectedCount = comparison.results.length;
  } else {
    selectedLabel = filter.options[filter.selectedIndex].textContent;
    selectedCount = comparison.summary.statuses[mode] || 0;
  }
  document.querySelector("#selected-result-label").textContent = selectedLabel;
  document.querySelector("#selected-result-value").textContent = Number(selectedCount).toLocaleString();
  const rows = comparison.results.filter((row) => {
    if (mode === "all") return true;
    if (mode === "flagged") return row.status !== "Match";
    return row.status === mode;
  });
  document.querySelector("#results-body").innerHTML = rows.map((row) => `
    <tr>
      <td><span class="status ${statusClass(row.status)}">${escapeHtml(row.status)}</span></td>
      <td class="mono">${escapeHtml(row.employeeId)}</td>
      <td>${escapeHtml(row.date)}</td>
      <td>${escapeHtml(row.ekName || "—")}</td>
      <td>${escapeHtml(row.saviourName || "—")}</td>
      <td class="mono">${escapeHtml(row.ekIn || "—")}</td>
      <td class="mono">${escapeHtml(row.saviourIn || "—")}</td>
      <td>${formatDifference(row.inDifference)}</td>
      <td class="mono">${escapeHtml(row.ekOut || "—")}</td>
      <td class="mono">${escapeHtml(row.saviourOut || "—")}</td>
      <td>${formatDifference(row.outDifference)}</td>
      <td class="details-cell">${escapeHtml(row.details)}</td>
    </tr>`).join("");
  document.querySelector("#empty-state").classList.toggle("hidden", rows.length > 0);
  document.querySelector("#result-count").textContent = `Showing ${rows.length.toLocaleString()} of ${comparison.results.length.toLocaleString()} employee/date records.`;
}

function formatDifference(value) {
  return value === null ? "—" : `${value} min`;
}

function statusClass(status) {
  if (status === "Match") return "status-match";
  if (status === "Discrepancy") return "status-discrepancy";
  if (status === "Name mismatch") return "status-name";
  if (status === "Scope mismatch") return "status-scope";
  if (status.startsWith("Missing")) return "status-missing";
  return "status-review";
}

function exportFlags() {
  if (!comparison) return;
  const rows = comparison.results.filter((row) => row.status !== "Match");
  const columns = ["status", "employeeId", "date", "ekName", "saviourName", "ekIn", "saviourIn", "inDifference", "ekOut", "saviourOut", "outDifference", "details"];
  const csv = [columns.join(","), ...rows.map((row) => columns.map((column) => csvCell(row[column])).join(","))].join("\r\n");
  const blob = new Blob(["\ufeff", csv], { type: "text/csv;charset=utf-8" });
  const url = URL.createObjectURL(blob);
  const link = document.createElement("a");
  link.href = url;
  link.download = "attendance-discrepancies.csv";
  link.click();
  URL.revokeObjectURL(url);
}

function csvCell(value) {
  const raw = value === null || value === undefined ? "" : String(value);
  return `"${raw.replaceAll('"', '""')}"`;
}

function escapeHtml(value) {
  return String(value).replace(/[&<>"']/g, (char) => ({ "&": "&amp;", "<": "&lt;", ">": "&gt;", '"': "&quot;", "'": "&#39;" })[char]);
}
