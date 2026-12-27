// Role-specific screens: doctor directory, care team, and saved reports. Loaded after app.js.
let myDoctorId = null;

const byId = (id) => document.getElementById(id);
const profileFields = ["display_name", "specialty", "qualification", "experience_years", "clinic", "contact", "about"];

async function sendJson(url, method, body) {
  await ensureCsrfToken();
  return apiRequest(url, { method, body: body === undefined ? undefined : JSON.stringify(body) });
}

function applyRoleLayout(user) {
  myDoctorId = user.role === "doctor" ? user.user_id : null;
  byId("doctorsNav").hidden = false;
  byId("saveReportBlock").hidden = false;
  byId("saveReportPatientLabel").hidden = user.role !== "doctor";
  fillReportPatientOptions();
  if (user.role !== "patient") return;

  const navText = document.querySelector(".nav-list [data-page='patients']").lastChild;
  navText.textContent = " My profile";
  document.querySelector("#patientsPage h2").textContent = "My record";
  document.querySelector("#patientsPage .page-heading p:last-child").textContent = "Your own record, care team and saved reports.";
  // A patient's Reports page shows only their own saved reports.
  const page = byId("reportsPage");
  [...page.children].forEach((child) => {
    if (!child.classList.contains("page-heading") && child.id !== "myReportsPanel") child.hidden = true;
  });
  page.querySelector(".page-heading .eyebrow").textContent = "Your records";
  page.querySelector("h2").textContent = "My reports";
  page.querySelector(".page-heading p:last-child").textContent = "Reports saved to your record.";
  byId("myReportsPanel").hidden = false;
  loadReportsInto(byId("myReportsList"), user.patient_id);
}

function formatReportDate(value) {
  return new Date(value).toLocaleString(undefined, { dateStyle: "medium", timeStyle: "short" });
}

async function loadReportsInto(container, patientId) {
  if (!container || !patientId) return;
  container.dataset.patientId = patientId;
  container.innerHTML = "<p>Loading reports…</p>";
  try {
    const { reports } = await apiRequest(`/api/patients/${encodeURIComponent(patientId)}/reports`);
    if (container.dataset.patientId !== patientId) return;
    container.innerHTML = reports.length ? reports.map((report) => `
      <article class="saved-report">
        <header><strong>${escapeHTML(formatReportDate(report.created_at))}</strong><span>Added by ${escapeHTML(report.added_by)}</span>
          ${report.can_delete ? `<button type="button" class="secondary-button" data-delete-report="${Number(report.report_id)}">Delete</button>` : ""}</header>
        <dl>${conditionMarkerFields.filter(({ key }) => Number.isFinite(report.markers[key])).map(({ key, label, unit }) =>
          `<div><dt>${escapeHTML(label)}</dt><dd>${report.markers[key]} ${escapeHTML(unit)}</dd></div>`).join("")}</dl>
      </article>`).join("") : '<p class="empty-state">No saved reports yet.</p>';
  } catch (error) {
    container.innerHTML = `<p class="empty-state">Could not load reports: ${escapeHTML(error.message)}</p>`;
  }
}

function renderRecordExtras(patient) {
  const section = byId("recordExtras");
  if (!section || !currentUser) return;
  const team = patient.care_team || [];
  const actions = currentRole !== "doctor" ? "" : `<div class="record-actions">
      <button type="button" class="secondary-button" data-care="${patient.is_mine ? "leave" : "join"}">${patient.is_mine ? "Remove from my patients" : "Add to my patients"}</button>
      ${patient.is_mine && !patient.has_account ? '<button type="button" class="secondary-button" data-care="code">Create sign-in code</button>' : ""}
    </div>`;
  section.dataset.recordId = patient.id;
  section.innerHTML = `
    <h3>Care team</h3>
    ${team.length ? `<ul>${team.map((doctor) => `<li><strong>${escapeHTML(doctor.name)}</strong> · ${escapeHTML(doctor.specialty || "Speciality not added")}</li>`).join("")}</ul>` : "<p>No doctor is assigned yet.</p>"}
    ${actions}
    <h3>Saved reports</h3>
    <div class="saved-report-list"></div>`;
  loadReportsInto(section.querySelector(".saved-report-list"), patient.id);
}

async function reloadPatients() {
  const response = await apiRequest("/api/patients");
  patients = response.patients.map(normalizeLoadedPatient);
  renderPatients();
  renderPatientDirectory();
}

document.addEventListener("click", async (event) => {
  const careButton = event.target.closest("[data-care]");
  const deleteButton = event.target.closest("[data-delete-report]");
  if (!careButton && !deleteButton) return;
  const button = careButton || deleteButton;
  button.disabled = true;
  try {
    if (deleteButton) {
      if (!window.confirm("Delete this saved report permanently?")) return;
      const container = deleteButton.closest(".saved-report-list");
      await sendJson(`/api/reports/${deleteButton.dataset.deleteReport}`, "DELETE");
      await loadReportsInto(container, container.dataset.patientId);
      return;
    }
    const patient = patients.find((item) => item.id === byId("recordExtras").dataset.recordId);
    const url = `/api/patients/${encodeURIComponent(patient.id)}`;
    if (careButton.dataset.care === "code") {
      const response = await sendJson(`${url}/registration-code`, "POST", {});
      closeProfile();
      showRegistrationCode(response.registration_code, patient.id, patient.name);
      return;
    }
    await sendJson(`${url}/care`, careButton.dataset.care === "join" ? "POST" : "DELETE");
    await reloadPatients();
    const updated = patients.find((item) => item.id === patient.id);
    if (updated) renderRecordExtras(updated);
  } catch (error) {
    showToast(error.message);
  } finally {
    button.disabled = false;
  }
});

function fillReportPatientOptions() {
  const select = byId("saveReportPatient");
  if (!select) return;
  const selected = select.value;
  const mine = patients.filter((patient) => patient.is_mine);
  select.innerHTML = `<option value="">${mine.length ? "Choose a patient" : "You have no patients yet"}</option>` +
    mine.map((patient) => `<option value="${escapeHTML(patient.id)}">${escapeHTML(patient.name)} (${escapeHTML(patient.id)})</option>`).join("");
  select.value = mine.some((patient) => patient.id === selected) ? selected : "";
}

let lastSavedReport = "";
byId("saveReportBtn").addEventListener("click", async () => {
  const form = byId("datasetCheckForm");
  const status = byId("saveReportStatus");
  const button = byId("saveReportBtn");
  const markers = {};
  conditionMarkerFields.forEach(({ key }) => {
    const raw = form.elements.namedItem(key).value;
    if (raw !== "" && Number.isFinite(Number(raw))) markers[key] = Number(raw);
  });
  const patientId = currentRole === "doctor" ? byId("saveReportPatient").value : currentUser.patient_id;
  if (!Object.keys(markers).length) {
    status.textContent = "Scan a report or enter at least one value first.";
    return;
  }
  if (!patientId) {
    status.textContent = "Choose which patient this report belongs to.";
    return;
  }
  const signature = JSON.stringify([patientId, markers]);
  if (signature === lastSavedReport) {
    status.textContent = "These values are already saved.";
    return;
  }
  button.disabled = true;
  try {
    await sendJson("/api/reports", "POST", { patient_id: patientId, markers });
    lastSavedReport = signature;
    status.textContent = `Saved ${Object.keys(markers).length} values to the record.`;
    if (currentRole === "patient") loadReportsInto(byId("myReportsList"), patientId);
  } catch (error) {
    status.textContent = `Not saved: ${error.message}`;
  } finally {
    button.disabled = false;
  }
});

async function renderDoctorsPage() {
  const grid = byId("doctorGrid");
  grid.innerHTML = "<p>Loading doctors…</p>";
  try {
    const { doctors } = await apiRequest("/api/doctors");
    byId("doctorsIntro").textContent = currentRole === "patient"
      ? "All doctors and their specialities. Your own doctors are marked."
      : "Your colleagues. You can edit only your own profile.";
    grid.innerHTML = doctors.length ? doctors.map((doctor) => {
      const tag = doctor.is_me ? "You" : doctor.is_my_doctor ? "Your doctor" : "";
      const details = [
        ["Qualification", doctor.qualification],
        ["Experience", doctor.experience_years === null ? "" : `${doctor.experience_years} years`],
        ["Clinic", doctor.clinic],
        ["Contact", doctor.contact]
      ].filter(([, value]) => value);
      return `<article class="doctor-card">
        <header><h3>${escapeHTML(doctor.display_name)}</h3>${tag ? `<span class="target-chip">${tag}</span>` : ""}</header>
        <p class="doctor-specialty">${escapeHTML(doctor.specialty || "Speciality not added")}</p>
        ${details.map(([label, value]) => `<p><b>${label}:</b> ${escapeHTML(value)}</p>`).join("")}
        ${doctor.about ? `<p>${escapeHTML(doctor.about)}</p>` : ""}
      </article>`;
    }).join("") : '<p class="empty-state">No doctors have registered yet.</p>';
    const me = doctors.find((doctor) => doctor.is_me);
    byId("myProfilePanel").hidden = !me;
    if (me) profileFields.forEach((field) => { byId("myProfileForm").elements.namedItem(field).value = me[field] ?? ""; });
  } catch (error) {
    grid.innerHTML = `<p class="empty-state">Could not load doctors: ${escapeHTML(error.message)}</p>`;
  }
}

byId("myProfileForm").addEventListener("submit", async (event) => {
  event.preventDefault();
  const body = Object.fromEntries(new FormData(event.currentTarget));
  const status = byId("myProfileStatus");
  try {
    await sendJson("/api/doctors/me", "PUT", body);
    status.textContent = "Profile saved.";
    currentUser.display_name = body.display_name;
    byId("sidebarUserName").textContent = body.display_name;
    await renderDoctorsPage();
    await reloadPatients();
  } catch (error) {
    status.textContent = `Not saved: ${error.message}`;
  }
});

restoreSession();
