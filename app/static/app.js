/* Mission Planning Dashboard — frontend logic.
   Vanilla JS, token kept in sessionStorage.*/

// This is a shorthand helper for document.getElementById.
const $ = (id) => document.getElementById(id);
// This restores the saved session so a page refresh does not log the user out.
let session = JSON.parse(sessionStorage.getItem("mpd-session") || "null");
// This tracks which mission is being edited; null means we are creating a new one.
let editingId = null;

// ---------------------------------------------------------------- api
// This method wraps fetch so every request gets the auth header and error handling.
async function api(path, opts = {}) {
  const headers = { "Content-Type": "application/json", ...(opts.headers || {}) };
  // This attaches the bearer token when the user is logged in.
  if (session) headers.Authorization = `Bearer ${session.token}`;
  const res = await fetch(path, { ...opts, headers });
  // This signs the user out automatically if the token has expired.
  if (res.status === 401 && session) { signOut(); throw new Error("Session expired — sign in again"); }
  // This turns API error responses into readable error messages.
  if (!res.ok) {
    const body = await res.json().catch(() => ({}));
    const detail = body.detail;
    throw new Error(Array.isArray(detail) ? detail.map((d) => d.msg).join("; ") : detail || res.statusText);
  }
  return res.status === 204 ? null : res.json();
}

// ---------------------------------------------------------------- auth
// This method shows the login screen and hides the main app.
function showLogin() {
  $("login-view").classList.remove("hidden");
  $("app-view").classList.add("hidden");
}

// This method shows the main app and adjusts the UI to the user's role.
function showApp() {
  $("login-view").classList.add("hidden");
  $("app-view").classList.remove("hidden");
  $("user-name").textContent = session.display_name;
  $("user-role").textContent = session.role;
  // This decides which controls the current role is allowed to see.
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

// This handles the sign-in button: it calls the API and saves the session.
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
    // This shows the login error inline instead of a popup.
    $("login-error").textContent = e.message;
  }
});
$("login-pass").addEventListener("keydown", (e) => { if (e.key === "Enter") $("login-btn").click(); });
$("logout-btn").addEventListener("click", signOut);

// ---------------------------------------------------------------- tabs
// This method switches between the mission board and the audit trail views.
function switchTab(name) {
  document.querySelectorAll(".tab").forEach((t) => t.classList.toggle("active", t.dataset.tab === name));
  $("board-view").classList.toggle("hidden", name !== "board");
  $("audit-view").classList.toggle("hidden", name !== "audit");
  // This refreshes the audit data every time that tab is opened.
  if (name === "audit") loadAudit();
}
$("tabs").addEventListener("click", (e) => {
  if (e.target.classList.contains("tab")) switchTab(e.target.dataset.tab);
});

// ---------------------------------------------------------------- missions
// This makes ISO timestamps easier to read by replacing the T with a space.
const fmt = (iso) => iso.replace("T", " ");

// This method fetches all missions and rebuilds the board with role-aware buttons.
async function loadMissions() {
  const missions = await api("/api/missions");
  $("board-count").textContent = `${missions.length} missions on the board`;
  const list = $("mission-list");
  list.innerHTML = "";
  // This shows a friendly empty state when there are no missions yet.
  if (!missions.length) {
    list.innerHTML = '<p class="mono-label">No missions yet. Create the first one to start the queue.</p>';
    return;
  }
  const role = session.role;
  for (const m of missions) {
    // This builds one card per mission; esc() protects against injected HTML.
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
    // This is a small helper that creates one action button on the card.
    const btn = (label, cls, fn) => {
      const b = document.createElement("button");
      b.className = `btn small ${cls}`;
      b.textContent = label;
      b.addEventListener("click", fn);
      actions.appendChild(b);
    };
    const planner = ["planner", "admin"].includes(role);
    const approver = ["approver", "admin"].includes(role);
    // This shows edit/submit buttons only to planners on editable missions.
    if (planner && ["DRAFT", "REJECTED"].includes(m.status)) {
      btn("Edit", "ghost", () => openEditor(m));
      btn("Submit for approval", "primary", () => act(`/api/missions/${m.id}/submit`));
    }
    // This shows approve/reject buttons only to approvers on submitted missions.
    if (approver && m.status === "SUBMITTED") {
      btn("Approve", "primary", () => act(`/api/missions/${m.id}/approve`));
      btn("Reject", "danger", () => rejectFlow(m.id));
    }
    // This lets approvers close out an approved mission.
    if (approver && m.status === "APPROVED") {
      btn("Mark executed", "ghost", () => act(`/api/missions/${m.id}/execute`));
    }
    // This gives admins a delete button with a confirmation prompt.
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

// This method asks the approver for a rejection reason before sending it.
async function rejectFlow(id) {
  const reason = prompt("Reason for returning this mission to the planner:");
  if (!reason) return;
  try {
    await api(`/api/missions/${id}/reject`, { method: "POST", body: JSON.stringify({ reason }) });
    await loadMissions();
  } catch (e) { alert(e.message); }
}

// This method escapes HTML characters so user input cannot inject markup (XSS protection).
function esc(s) {
  return String(s).replace(/[&<>"']/g, (c) =>
    ({ "&": "&amp;", "<": "&lt;", ">": "&gt;", '"': "&quot;", "'": "&#39;" }[c]));
}

// ---------------------------------------------------------------- editor
// This method opens the modal, either blank for a new mission or pre-filled for editing.
function openEditor(mission = null) {
  editingId = mission ? mission.id : null;
  $("editor-title").textContent = mission ? `Edit ${mission.callsign}` : "New mission";
  // This pre-fills every field when editing, or clears them for a new mission.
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
// This closes the modal when the user clicks the dark background outside it.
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
    // This shows validation errors from the server inside the modal.
    $("editor-error").textContent = e.message;
  }
});

// ---------------------------------------------------------------- audit
// This method fetches the audit log.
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
// This decides the starting screen: the app if a session exists, otherwise login.
session ? showApp() : showLogin();