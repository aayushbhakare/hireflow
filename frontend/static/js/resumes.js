"use strict";

(function () {
  const state = {
    activeResumeId: null,
    activeReviewedData: null,
    pollTimer: null,
  };

  const STRUCTURED_SECTIONS = [
    { key: "education", label: "Education", fields: ["institution", "degree", "field_of_study", "start_date", "end_date", "grade"] },
    { key: "experience", label: "Work Experience", fields: ["company_name", "role_title", "location", "start_date", "end_date", "description"] },
    { key: "internships", label: "Internships", fields: ["company_name", "role_title", "location", "start_date", "end_date", "description"] },
    { key: "projects", label: "Projects", fields: ["title", "role", "description"] },
    { key: "certifications", label: "Certifications", fields: ["name", "issuing_organization"] },
    { key: "languages", label: "Languages", fields: ["name", "proficiency"] },
  ];

  const banner = document.getElementById("status-banner");
  const authPanel = document.getElementById("auth-panel");
  const libraryPanel = document.getElementById("library-panel");
  const userEmailEl = document.getElementById("user-email");
  const resumeListEl = document.getElementById("resume-list");
  const resumeLoadingEl = document.getElementById("resume-loading");
  const resumeEmptyEl = document.getElementById("resume-empty");
  const reviewPanel = document.getElementById("review-panel");
  const reviewAlertsEl = document.getElementById("review-alerts");
  const structuredSectionsEl = document.getElementById("structured-sections");

  function getCookie(name) {
    const match = document.cookie.match(new RegExp("(?:^|; )" + name + "=([^;]*)"));
    return match ? decodeURIComponent(match[1]) : "";
  }

  async function ensureCsrfCookie() {
    if (!getCookie("csrftoken")) {
      await fetch("/api/auth/csrf/", { credentials: "same-origin" });
    }
    return getCookie("csrftoken");
  }

  async function apiFetch(url, options = {}) {
    const method = (options.method || "GET").toUpperCase();
    const headers = new Headers(options.headers || {});
    if (!["GET", "HEAD", "OPTIONS"].includes(method)) {
      headers.set("X-CSRFToken", await ensureCsrfCookie());
    }
    const response = await fetch(url, { ...options, headers, credentials: "same-origin" });
    const contentType = response.headers.get("content-type") || "";
    const payload = contentType.includes("application/json") ? await response.json() : null;
    if (!response.ok) {
      const detail = payload ? extractErrorMessage(payload) : `Request failed (${response.status})`;
      const error = new Error(detail);
      error.status = response.status;
      throw error;
    }
    return payload;
  }

  function extractErrorMessage(payload) {
    if (typeof payload.detail === "string") return payload.detail;
    const parts = [];
    for (const [key, val] of Object.entries(payload)) {
      if (Array.isArray(val)) parts.push(`${key}: ${val.join(", ")}`);
      else if (typeof val === "string") parts.push(`${key}: ${val}`);
    }
    return parts.join(" | ") || "Validation error.";
  }

  function showBanner(message, kind = "info") {
    banner.textContent = message;
    banner.className = `banner banner--${kind}`;
  }

  function clearBanner() {
    banner.className = "banner hidden";
    banner.textContent = "";
  }

  function switchAuthTab(tabName) {
    document.querySelectorAll("[data-auth-tab]").forEach((btn) => {
      btn.classList.toggle("active", btn.dataset.authTab === tabName);
    });
    document.getElementById("login-form").classList.toggle("hidden", tabName !== "login");
    document.getElementById("register-form").classList.toggle("hidden", tabName !== "register");
    document.getElementById("verify-form").classList.toggle("hidden", tabName !== "verify");
  }

  async function checkSession() {
    try {
      const me = await apiFetch("/api/auth/me/");
      userEmailEl.textContent = me.email;
      authPanel.classList.add("hidden");
      libraryPanel.classList.remove("hidden");
      await loadResumes();
    } catch (err) {
      if (err.status === 401 || err.status === 403) {
        authPanel.classList.remove("hidden");
        libraryPanel.classList.add("hidden");
        stopPolling();
        return;
      }
      showBanner(err.message, "error");
    }
  }

  function formatBytes(bytes) {
    if (bytes < 1024) return `${bytes} B`;
    if (bytes < 1024 * 1024) return `${(bytes / 1024).toFixed(1)} KB`;
    return `${(bytes / (1024 * 1024)).toFixed(2)} MB`;
  }

  function statusBadgeClass(statusValue) {
    if (statusValue === "completed") return "badge--completed";
    if (statusValue === "failed") return "badge--failed";
    return "badge--processing";
  }

  function stopPolling() {
    if (state.pollTimer !== null) {
      clearInterval(state.pollTimer);
      state.pollTimer = null;
    }
  }

  function updatePolling(resumes) {
    const active = resumes.some((r) => ["uploaded", "pending_processing", "processing"].includes(r.processing_status));
    if (active && state.pollTimer === null) {
      state.pollTimer = setInterval(() => loadResumes({ quiet: true }), 2000);
    } else if (!active) {
      stopPolling();
    }
  }

  async function loadResumes({ quiet = false } = {}) {
    if (!quiet) resumeLoadingEl.classList.remove("hidden");
    try {
      const resumes = await apiFetch("/api/resumes/");
      renderResumeList(resumes);
      updatePolling(resumes);
    } catch (err) {
      showBanner(err.message, "error");
    } finally {
      resumeLoadingEl.classList.add("hidden");
    }
  }

  function makeButton(label, className, onClick) {
    const btn = document.createElement("button");
    btn.type = "button";
    btn.className = `btn ${className}`;
    btn.textContent = label;
    btn.addEventListener("click", onClick);
    return btn;
  }

  function renderResumeList(resumes) {
    resumeListEl.textContent = "";
    resumeEmptyEl.classList.toggle("hidden", resumes.length > 0);

    for (const resume of resumes) {
      const card = document.createElement("article");
      card.className = "resume-card";

      const top = document.createElement("div");
      top.className = "resume-card-top";

      const info = document.createElement("div");
      const title = document.createElement("div");
      title.className = "resume-title";
      title.textContent = resume.title;
      const meta = document.createElement("div");
      meta.className = "muted";
      meta.textContent = `${resume.original_filename} · ${resume.file_format.toUpperCase()} · ${formatBytes(resume.file_size)}`;
      info.appendChild(title);
      info.appendChild(meta);

      const badges = document.createElement("div");
      badges.className = "badge-row";

      if (resume.is_preferred) {
        const prefBadge = document.createElement("span");
        prefBadge.className = "badge badge--preferred";
        prefBadge.textContent = "Preferred";
        badges.appendChild(prefBadge);
      }

      const statusBadge = document.createElement("span");
      statusBadge.className = `badge ${statusBadgeClass(resume.processing_status)}`;
      statusBadge.textContent = resume.processing_status.replace(/_/g, " ");
      badges.appendChild(statusBadge);

      top.appendChild(info);
      top.appendChild(badges);
      card.appendChild(top);

      if (resume.processing_error) {
        const errLine = document.createElement("p");
        errLine.className = "muted";
        errLine.textContent = `Error: ${resume.processing_error}`;
        card.appendChild(errLine);
      }

      const actions = document.createElement("div");
      actions.className = "resume-actions";

      if (resume.processing_status === "completed") {
        actions.appendChild(makeButton("Review & Confirm", "btn-primary", () => openReview(resume)));
      }

      const downloadLink = document.createElement("a");
      downloadLink.className = "btn btn-secondary";
      downloadLink.href = `/api/resumes/${resume.id}/download/`;
      downloadLink.textContent = "Download";
      actions.appendChild(downloadLink);

      actions.appendChild(makeButton("Rename", "btn-secondary", () => renameResume(resume)));

      if (!resume.is_preferred) {
        actions.appendChild(makeButton("Set Preferred", "btn-secondary", () => setPreferred(resume.id)));
      }

      if (resume.processing_status === "failed" || resume.processing_status === "uploaded") {
        actions.appendChild(makeButton("Retry", "btn-secondary", () => retryResume(resume.id)));
      }

      actions.appendChild(makeButton("Delete", "btn-danger", () => deleteResume(resume)));

      card.appendChild(actions);
      resumeListEl.appendChild(card);
    }
  }

  async function renameResume(resume) {
    const nextTitle = window.prompt("New resume title:", resume.title);
    if (nextTitle === null || !nextTitle.trim()) return;
    try {
      await apiFetch(`/api/resumes/${resume.id}/`, {
        method: "PATCH",
        headers: { "Content-Type": "application/json" },
        body: JSON.stringify({ title: nextTitle.trim() }),
      });
      showBanner("Resume title updated.", "success");
      await loadResumes();
    } catch (err) {
      showBanner(err.message, "error");
    }
  }

  async function setPreferred(resumeId) {
    try {
      await apiFetch(`/api/resumes/${resumeId}/set-preferred/`, { method: "POST" });
      showBanner("Preferred resume updated.", "success");
      await loadResumes();
    } catch (err) {
      showBanner(err.message, "error");
    }
  }

  async function retryResume(resumeId) {
    try {
      await apiFetch(`/api/resumes/${resumeId}/retry/`, { method: "POST" });
      showBanner("Reprocessing queued.", "info");
      await loadResumes();
    } catch (err) {
      showBanner(err.message, "error");
    }
  }

  async function deleteResume(resume) {
    if (!window.confirm(`Delete "${resume.title}" permanently?`)) return;
    try {
      await apiFetch(`/api/resumes/${resume.id}/`, { method: "DELETE" });
      if (state.activeResumeId === resume.id) closeReview();
      showBanner("Resume deleted.", "success");
      await loadResumes();
    } catch (err) {
      showBanner(err.message, "error");
    }
  }

  async function openReview(resume) {
    try {
      const extraction = await apiFetch(`/api/resumes/${resume.id}/extraction/`);
      state.activeResumeId = resume.id;
      state.activeReviewedData = JSON.parse(JSON.stringify(extraction.reviewed_data || {}));
      document.getElementById("review-heading").textContent = `Review: ${resume.title}`;
      renderReviewAlerts(extraction);
      populateReviewForm(state.activeReviewedData);
      reviewPanel.classList.remove("hidden");
      reviewPanel.scrollIntoView({ behavior: "smooth" });
    } catch (err) {
      showBanner(err.message, "error");
    }
  }

  function closeReview() {
    state.activeResumeId = null;
    state.activeReviewedData = null;
    reviewPanel.classList.add("hidden");
  }

  function renderReviewAlerts(extraction) {
    reviewAlertsEl.textContent = "";
    const addNote = (text, kind) => {
      const box = document.createElement("div");
      box.className = `banner banner--${kind}`;
      box.textContent = text;
      reviewAlertsEl.appendChild(box);
    };
    if (extraction.missing_sections && extraction.missing_sections.length) {
      addNote(`Missing sections: ${extraction.missing_sections.join(", ")}`, "info");
    }
    if (extraction.uncertain_fields && extraction.uncertain_fields.length) {
      const reasons = extraction.uncertain_fields.map((u) => `${u.field}: ${u.reason}`).join(" | ");
      addNote(`Uncertain fields: ${reasons}`, "info");
    }
    if (extraction.conflicts_with_profile && extraction.conflicts_with_profile.length) {
      const conflicts = extraction.conflicts_with_profile
        .map((c) => `${c.field} (profile="${c.profile_value}" vs resume="${c.resume_value}")`)
        .join(" | ");
      addNote(`Conflicts with verified profile: ${conflicts}`, "error");
    }
  }

  function populateReviewForm(data) {
    const form = document.getElementById("review-form");
    const personal = data.personal || {};
    ["full_name", "contact_email", "phone", "location", "linkedin_url", "github_url"].forEach((name) => {
      form.elements[name].value = personal[name] || "";
    });
    form.elements.summary.value = data.summary || "";
    form.elements.technical_skills.value = (data.technical_skills || []).join(", ");
    form.elements.non_technical_skills.value = (data.non_technical_skills || []).join(", ");

    structuredSectionsEl.textContent = "";
    for (const section of STRUCTURED_SECTIONS) {
      const items = data[section.key] || [];
      if (!items.length) continue;

      const heading = document.createElement("h3");
      heading.textContent = section.label;
      structuredSectionsEl.appendChild(heading);

      const grid = document.createElement("div");
      grid.className = "entry-grid";

      items.forEach((item, index) => {
        const card = document.createElement("div");
        card.className = "entry-card form-grid";
        section.fields.forEach((field) => {
          const label = document.createElement("label");
          label.textContent = field.replace(/_/g, " ");
          const input = field === "description" ? document.createElement("textarea") : document.createElement("input");
          if (field !== "description") input.type = field.endsWith("_date") ? "date" : "text";
          else input.rows = 2;
          input.value = item[field] || "";
          input.dataset.section = section.key;
          input.dataset.index = String(index);
          input.dataset.field = field;
          label.appendChild(input);
          card.appendChild(label);
        });
        grid.appendChild(card);
      });
      structuredSectionsEl.appendChild(grid);
    }
  }

  function collectReviewedData() {
    const form = document.getElementById("review-form");
    const nextData = JSON.parse(JSON.stringify(state.activeReviewedData || {}));
    nextData.personal = nextData.personal || {};
    ["full_name", "contact_email", "phone", "location", "linkedin_url", "github_url"].forEach((name) => {
      nextData.personal[name] = form.elements[name].value.trim();
    });
    nextData.summary = form.elements.summary.value.trim();
    nextData.technical_skills = form.elements.technical_skills.value
      .split(",")
      .map((s) => s.trim())
      .filter(Boolean);
    nextData.non_technical_skills = form.elements.non_technical_skills.value
      .split(",")
      .map((s) => s.trim())
      .filter(Boolean);

    structuredSectionsEl.querySelectorAll("[data-section]").forEach((input) => {
      const sectionKey = input.dataset.section;
      const index = Number(input.dataset.index);
      const field = input.dataset.field;
      if (nextData[sectionKey] && nextData[sectionKey][index]) {
        const val = input.value.trim();
        nextData[sectionKey][index][field] = field.endsWith("_date") ? (val || null) : val;
      }
    });
    return nextData;
  }

  document.querySelectorAll("[data-auth-tab]").forEach((btn) => {
    btn.addEventListener("click", () => switchAuthTab(btn.dataset.authTab));
  });

  document.getElementById("login-form").addEventListener("submit", async (e) => {
    e.preventDefault();
    clearBanner();
    const form = e.target;
    try {
      await apiFetch("/api/auth/login/", {
        method: "POST",
        headers: { "Content-Type": "application/json" },
        body: JSON.stringify({ email: form.email.value, password: form.password.value }),
      });
      form.reset();
      await checkSession();
    } catch (err) {
      showBanner(err.message, "error");
    }
  });

  document.getElementById("register-form").addEventListener("submit", async (e) => {
    e.preventDefault();
    clearBanner();
    const form = e.target;
    try {
      const data = await apiFetch("/api/auth/register/", {
        method: "POST",
        headers: { "Content-Type": "application/json" },
        body: JSON.stringify({ email: form.email.value, password: form.password.value }),
      });
      document.getElementById("verify-form").email.value = form.email.value;
      form.reset();
      switchAuthTab("verify");
      showBanner(data.detail, "success");
    } catch (err) {
      showBanner(err.message, "error");
    }
  });

  document.getElementById("verify-form").addEventListener("submit", async (e) => {
    e.preventDefault();
    clearBanner();
    const form = e.target;
    try {
      const data = await apiFetch("/api/auth/verify-email/", {
        method: "POST",
        headers: { "Content-Type": "application/json" },
        body: JSON.stringify({ email: form.email.value, otp: form.otp.value }),
      });
      form.reset();
      switchAuthTab("login");
      showBanner(data.detail, "success");
    } catch (err) {
      showBanner(err.message, "error");
    }
  });

  document.getElementById("logout-btn").addEventListener("click", async () => {
    try {
      await apiFetch("/api/auth/logout/", { method: "POST" });
      closeReview();
      await checkSession();
    } catch (err) {
      showBanner(err.message, "error");
    }
  });

  document.getElementById("upload-form").addEventListener("submit", async (e) => {
    e.preventDefault();
    clearBanner();
    const form = e.target;
    const submitBtn = document.getElementById("upload-submit");
    submitBtn.disabled = true;
    submitBtn.textContent = "Uploading...";
    try {
      const formData = new FormData(form);
      if (!form.is_preferred.checked) formData.delete("is_preferred");
      else formData.set("is_preferred", "true");

      await apiFetch("/api/resumes/", { method: "POST", body: formData });
      form.reset();
      showBanner("Resume uploaded and queued for processing.", "success");
      await loadResumes();
    } catch (err) {
      showBanner(err.message, "error");
    } finally {
      submitBtn.disabled = false;
      submitBtn.textContent = "Upload Resume";
    }
  });

  document.getElementById("refresh-btn").addEventListener("click", () => loadResumes());
  document.getElementById("close-review-btn").addEventListener("click", closeReview);

  document.getElementById("review-form").addEventListener("submit", async (e) => {
    e.preventDefault();
    if (!state.activeResumeId) return;
    try {
      const updated = await apiFetch(`/api/resumes/${state.activeResumeId}/extraction/`, {
        method: "PATCH",
        headers: { "Content-Type": "application/json" },
        body: JSON.stringify({ reviewed_data: collectReviewedData() }),
      });
      state.activeReviewedData = updated.reviewed_data;
      renderReviewAlerts(updated);
      showBanner("Reviewed resume fields saved.", "success");
    } catch (err) {
      showBanner(err.message, "error");
    }
  });

  document.getElementById("confirm-form").addEventListener("submit", async (e) => {
    e.preventDefault();
    if (!state.activeResumeId) return;
    const form = e.target;
    const personal_fields = Array.from(form.querySelectorAll('input[name="personal_fields"]:checked')).map((el) => el.value);
    const sections = Array.from(form.querySelectorAll('input[name="sections"]:checked')).map((el) => el.value);
    const overwrite_existing = form.elements.overwrite_existing.checked;

    try {
      const result = await apiFetch(`/api/resumes/${state.activeResumeId}/confirm-profile/`, {
        method: "POST",
        headers: { "Content-Type": "application/json" },
        body: JSON.stringify({ personal_fields, sections, overwrite_existing }),
      });
      showBanner(
        `Profile updated (updated fields: ${result.updated_fields.length}, skipped conflicts: ${result.skipped_existing.length}).`,
        "success"
      );
      const extraction = await apiFetch(`/api/resumes/${state.activeResumeId}/extraction/`);
      renderReviewAlerts(extraction);
    } catch (err) {
      showBanner(err.message, "error");
    }
  });

  checkSession();
})();
