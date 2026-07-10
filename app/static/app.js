/* Mission Planning Dashboard — frontend logic.
   Vanilla JS, token kept in sessionStorage. The UI is role-aware, but the
   server is the real gatekeeper: every action is re-checked by the API. */

const $ = (id) => document.getElementById(id);
let session = JSON.parse(sessionStorage.getItem("mpd-session") || "null");
let editingId = null;

// ---------------------------------------------------------------- api
async function api(path, opts = {}) {
  const headers = { "Content-Type": "application/json", ...(opts.headers || {}) };
  if (session) headers.Authorization = `Bearer ${session.token}`;
  const res = await fetch(path, { ...opts, headers });
  if (res.status === 401 && session) { signOut(); throw new Error("Session expired — sign in again"); }
  if (!res.ok) {
    const body = await res.json().catch(() => ({}));
    const detail = body.detail;
    throw new Error(Array.isArray(detail) ? detail.map((d) => d.msg).join("; ") : detail || res.statusText);
  }
  return res.status === 204 ? null : res.json();
}

// ---------------------------------------------------------------- auth
function showLogin() {
  $("login-view").classList.remove("hidden");
  $("app-view").classList.add("hidden");
}

function showApp() {
  $("login-view").classList.add("hidden");
  $("app-view").classList.remove("hidden");
  $("user-name").textContent = session.display_name;
  $("user-role").textContent = session.role;
  const canPlan = ["planner", "admin"].includes(session.role);
  const canAudit = ["approver", "admin"].includes(session.role);
  $("new-mission-btn").hidden = !canPlan;
  $("audit-tab").hidden = !canAudit;
  switchTab("board");
  loadMissions();
}

function signOut() {
  session = null;
  sessionStorage.removeItem("mpd-session");
  showLogin();
}

$("login-btn").addEventListener("click", async () => {
  $("login-error").textContent = "";
  try {
    session = await api("/api/auth/login", {
      method: "POST",
      body: JSON.stringify({ username: $("login-user").value.trim(), password: $("login-pass").value }),
    });
    sessionStorage.setItem("mpd-session", JSON.stringify(session));
    showApp();
  } catch (e) {
    $("login-error").textContent = e.message;
  }
});
$("login-pass").addEventListener("keydown", (e) => { if (e.key === "Enter") $("login-btn").click(); });
$("logout-btn").addEventListener("click", signOut);

// ---------------------------------------------------------------- tabs
function switchTab(name) {
  document.querySelectorAll(".tab").forEach((t) => t.classList.toggle("active", t.dataset.tab === name));
  $("board-view").classList.toggle("hidden", name !== "board");
  $("audit-view").classList.toggle("hidden", name !== "audit");
  if (name === "audit") loadAudit();
}
$("tabs").addEventListener("click", (e) => {
  if (e.target.classList.contains("tab")) switchTab(e.target.dataset.tab);
});

// ---------------------------------------------------------------- missions
const fmt = (iso) => iso.replace("T", " ");

async function loadMissions() {
  const missions = await api("/api/missions");
  $("board-count").textContent = `${missions.length} missions on the board`;
  const list = $("mission-list");
  list.innerHTML = "";
  if (!missions.length) {
    list.innerHTML = '<p class="mono-label">No missions yet. Create the first one to start the queue.</p>';
    return;
  }
  const role = session.role;
  for (const m of missions) {
    const card = document.createElement("article");
    card.className = `mission-card p-${m.priority}`;
    card.innerHTML = `
      <div class="mission-head">
        <span class="callsign">${esc(m.callsign)}</span>
        <span class="meta">${esc(m.aor)} · ${esc(m.priority)} · ${fmt(esc(m.start_time))} → ${fmt(esc(m.end_time))}</span>
        <span class="stamp ${m.status}">${m.status}</span>
      </div>
      <p class="objective">${esc(m.objective)}</p>
      ${m.assets ? `<p class="assets">Assets: ${esc(m.assets)}</p>` : ""}
      ${m.rejection_reason ? `<p class="reject-note">Returned: ${esc(m.rejection_reason)}</p>` : ""}
      <div class="card-actions"></div>`;
    const actions = card.querySelector(".card-actions");
    const btn = (label, cls, fn) => {
      const b = document.createElement("button");
      b.className = `btn small ${cls}`;
      b.textContent = label;
      b.addEventListener("click", fn);
      actions.appendChild(b);
    };
    const planner = ["planner", "admin"].includes(role);
    const approver = ["approver", "admin"].includes(role);
    if (planner && ["DRAFT", "REJECTED"].includes(m.status)) {
      btn("Edit", "ghost", () => openEditor(m));
      btn("Submit for approval", "primary", () => act(`/api/missions/${m.id}/submit`));
    }
    if (approver && m.status === "SUBMITTED") {
      btn("Approve", "primary", () => act(`/api/missions/${m.id}/approve`));
      btn("Reject", "danger", () => rejectFlow(m.id));
    }
    if (approver && m.status === "APPROVED") {
      btn("Mark executed", "ghost", () => act(`/api/missions/${m.id}/execute`));
    }
    if (role === "admin") {
      btn("Delete", "danger", () => confirm(`Delete ${m.callsign}?`) && act(`/api/missions/${m.id}`, "DELETE"));
    }
    list.appendChild(card);
  }
}

async function act(path, method = "POST") {
  try { await api(path, { method }); await loadMissions(); }
  catch (e) { alert(e.message); }
}

async function rejectFlow(id) {
  const reason = prompt("Reason for returning this mission to the planner:");
  if (!reason) return;
  try {
    await api(`/api/missions/${id}/reject`, { method: "POST", body: JSON.stringify({ reason }) });
    await loadMissions();
  } catch (e) { alert(e.message); }
}

function esc(s) {
  return String(s).replace(/[&<>"']/g, (c) =>
    ({ "&": "&amp;", "<": "&lt;", ">": "&gt;", '"': "&quot;", "'": "&#39;" }[c]));
}

// ---------------------------------------------------------------- editor
function openEditor(mission = null) {
  editingId = mission ? mission.id : null;
  $("editor-title").textContent = mission ? `Edit ${mission.callsign}` : "New mission";
  $("f-callsign").value = mission ? mission.callsign : "";
  $("f-aor").value = mission ? mission.aor : "";
  $("f-objective").value = mission ? mission.objective : "";
  $("f-priority").value = mission ? mission.priority : "ROUTINE";
  $("f-start").value = mission ? mission.start_time : "";
  $("f-end").value = mission ? mission.end_time : "";
  $("f-assets").value = mission ? mission.assets : "";
  $("editor-error").textContent = "";
  $("editor-overlay").classList.remove("hidden");
  $("f-callsign").focus();
}

$("new-mission-btn").addEventListener("click", () => openEditor());
$("editor-cancel").addEventListener("click", () => $("editor-overlay").classList.add("hidden"));
$("editor-overlay").addEventListener("click", (e) => {
  if (e.target === $("editor-overlay")) $("editor-overlay").classList.add("hidden");
});

$("editor-save").addEventListener("click", async () => {
  const body = {
    callsign: $("f-callsign").value,
    aor: $("f-aor").value,
    objective: $("f-objective").value,
    priority: $("f-priority").value,
    start_time: $("f-start").value,
    end_time: $("f-end").value,
    assets: $("f-assets").value,
  };
  try {
    await api(editingId ? `/api/missions/${editingId}` : "/api/missions", {
      method: editingId ? "PUT" : "POST",
      body: JSON.stringify(body),
    });
    $("editor-overlay").classList.add("hidden");
    await loadMissions();
  } catch (e) {
    $("editor-error").textContent = e.message;
  }
});

// ---------------------------------------------------------------- audit
async function loadAudit() {
  const rows = await api("/api/audit?limit=200");
  const list = $("audit-list");
  list.innerHTML = "";
  for (const r of rows) {
    const div = document.createElement("div");
    div.className = "audit-row";
    div.innerHTML = `
      <span>${esc(r.ts)}</span>
      <span>${esc(r.actor)} (${esc(r.role)})</span>
      <span class="a-action">${esc(r.action)}</span>
      <span class="a-detail">${esc(r.entity)}${r.entity_id ? " #" + r.entity_id : ""} ${esc(r.detail || "")}</span>`;
    list.appendChild(div);
  }
}

// ---------------------------------------------------------------- boot
session ? showApp() : showLogin();
