"use strict";

(function () {
  const { apiFetch, showBanner, clearBanner, el, confirmModal, promptModal, initSession } = window.HireFlow;

  const state = {
    activeResumeId: null,
    activeReviewedData: null,
    activeAnalysisResume: null,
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
  const analysisPanel = document.getElementById("analysis-panel");
  const analysisMetaEl = document.getElementById("analysis-meta");
  const analysisStatusBox = document.getElementById("analysis-status-box");
  const analysisContentEl = document.getElementById("analysis-content");
  const refreshAnalysisBtn = document.getElementById("refresh-analysis-btn");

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
      const me = await initSession();
      if (!me) {
        authPanel.classList.remove("hidden");
        libraryPanel.classList.add("hidden");
        closeAnalysis();
        stopPolling();
        return;
      }
      userEmailEl.textContent = `Account: ${me.email}`;
      authPanel.classList.add("hidden");
      libraryPanel.classList.remove("hidden");
      await loadResumes();
    } catch (err) {
      showBanner(banner, err.message, "error");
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
    const active = resumes.some(
      (r) =>
        ["uploaded", "pending_processing", "processing"].includes(r.processing_status) ||
        ["pending", "processing"].includes(r.intelligence_status)
    );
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
      if (state.activeAnalysisResume) {
        const current = resumes.find((r) => r.id === state.activeAnalysisResume.id);
        if (current) {
          state.activeAnalysisResume = current;
          if (current.intelligence_status) {
            await fetchAndRenderAnalysis(current, { scroll: false });
          }
        }
      }
    } catch (err) {
      showBanner(banner, err.message, "error");
    } finally {
      resumeLoadingEl.classList.add("hidden");
    }
  }

  function makeButton(label, className, onClick) {
    return el("button", { type: "button", className: `btn btn-sm ${className}`, textContent: label, onClick });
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
      info.appendChild(el("div", { className: "resume-title", textContent: resume.title }));
      info.appendChild(
        el("div", {
          className: "muted",
          textContent: `${resume.original_filename} · ${resume.file_format.toUpperCase()} · ${formatBytes(resume.file_size)}`,
        })
      );

      const badges = document.createElement("div");
      badges.className = "badge-row";

      if (resume.is_preferred) {
        badges.appendChild(
          el("span", { className: "badge badge--preferred" }, [el("span", { className: "status-dot" }), "Preferred"])
        );
      }

      badges.appendChild(
        el("span", { className: `badge ${statusBadgeClass(resume.processing_status)}` }, [
          el("span", { className: "status-dot" }),
          resume.processing_status.replace(/_/g, " "),
        ])
      );

      if (resume.intelligence_status) {
        badges.appendChild(
          el("span", { className: `badge ${statusBadgeClass(resume.intelligence_status)}` }, [
            el("span", { className: "status-dot" }),
            `AI: ${resume.intelligence_status}`,
          ])
        );
      }
      if (resume.intelligence_stale) {
        badges.appendChild(el("span", { className: "badge badge--stale", textContent: "AI analysis stale" }));
      }

      top.appendChild(info);
      top.appendChild(badges);
      card.appendChild(top);

      if (resume.processing_error) {
        card.appendChild(el("p", { className: "muted", textContent: `Error: ${resume.processing_error}` }));
      }

      const actions = document.createElement("div");
      actions.className = "resume-actions";

      if (resume.processing_status === "completed") {
        actions.appendChild(makeButton("Review & Confirm", "btn-primary", () => openReview(resume)));
        if (resume.intelligence_status === "stale" || resume.intelligence_stale) {
          actions.appendChild(makeButton("Re-analyze (Stale)", "btn-secondary", () => startAnalysis(resume, { refresh: true })));
        } else if (resume.intelligence_status === "completed") {
          actions.appendChild(makeButton("View AI Analysis", "btn-secondary", () => openAnalysis(resume)));
        } else if (["pending", "processing"].includes(resume.intelligence_status)) {
          actions.appendChild(makeButton("AI Analyzing...", "btn-secondary", () => openAnalysis(resume)));
        } else {
          actions.appendChild(makeButton("Analyze Resume", "btn-secondary", () => startAnalysis(resume)));
        }
      }

      actions.appendChild(
        el("a", {
          className: "btn btn-secondary btn-sm",
          href: `/api/resumes/${resume.id}/download/`,
          textContent: "Download",
        })
      );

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
    const nextTitle = await promptModal({
      title: "Rename Resume",
      label: "Display title",
      initialValue: resume.title,
      confirmLabel: "Save Title",
    });
    if (!nextTitle) return;
    try {
      await apiFetch(`/api/resumes/${resume.id}/`, {
        method: "PATCH",
        headers: { "Content-Type": "application/json" },
        body: JSON.stringify({ title: nextTitle }),
      });
      showBanner(banner, "Resume title updated.", "success");
      await loadResumes();
    } catch (err) {
      showBanner(banner, err.message, "error");
    }
  }

  async function setPreferred(resumeId) {
    try {
      await apiFetch(`/api/resumes/${resumeId}/set-preferred/`, { method: "POST" });
      showBanner(banner, "Preferred resume updated.", "success");
      await loadResumes();
    } catch (err) {
      showBanner(banner, err.message, "error");
    }
  }

  async function retryResume(resumeId) {
    try {
      await apiFetch(`/api/resumes/${resumeId}/retry/`, { method: "POST" });
      showBanner(banner, "Reprocessing queued.", "info");
      await loadResumes();
    } catch (err) {
      showBanner(banner, err.message, "error");
    }
  }

  async function deleteResume(resume) {
    const confirmed = await confirmModal({
      title: "Delete Resume",
      message: `Permanently delete "${resume.title}" and its stored file?`,
      confirmLabel: "Delete",
      danger: true,
    });
    if (!confirmed) return;
    try {
      await apiFetch(`/api/resumes/${resume.id}/`, { method: "DELETE" });
      if (state.activeResumeId === resume.id) closeReview();
      if (state.activeAnalysisResume && state.activeAnalysisResume.id === resume.id) closeAnalysis();
      showBanner(banner, "Resume deleted.", "success");
      await loadResumes();
    } catch (err) {
      showBanner(banner, err.message, "error");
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
      showBanner(banner, err.message, "error");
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
      reviewAlertsEl.appendChild(el("div", { className: `banner banner--${kind}`, textContent: text }));
    };
    if (extraction.missing_sections && extraction.missing_sections.length) {
      addNote(`Missing sections: ${extraction.missing_sections.join(", ")}`, "info");
    }
    if (extraction.uncertain_fields && extraction.uncertain_fields.length) {
      const reasons = extraction.uncertain_fields.map((u) => `${u.field}: ${u.reason}`).join(" | ");
      addNote(`Uncertain fields: ${reasons}`, "warning");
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

      structuredSectionsEl.appendChild(el("h3", { textContent: section.label }));
      const grid = el("div", { className: "entry-grid" });

      items.forEach((item, index) => {
        const card = el("div", { className: "entry-card form-grid" });
        section.fields.forEach((field) => {
          const input = field === "description" ? document.createElement("textarea") : document.createElement("input");
          if (field !== "description") input.type = field.endsWith("_date") ? "date" : "text";
          else input.rows = 2;
          input.value = item[field] || "";
          input.dataset.section = section.key;
          input.dataset.index = String(index);
          input.dataset.field = field;
          card.appendChild(el("label", { className: field === "description" ? "span-all" : "" }, [field.replace(/_/g, " "), input]));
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
    clearBanner(banner);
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
      showBanner(banner, err.message, "error");
    }
  });

  document.getElementById("register-form").addEventListener("submit", async (e) => {
    e.preventDefault();
    clearBanner(banner);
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
      showBanner(banner, data.detail, "success");
    } catch (err) {
      showBanner(banner, err.message, "error");
    }
  });

  document.getElementById("verify-form").addEventListener("submit", async (e) => {
    e.preventDefault();
    clearBanner(banner);
    const form = e.target;
    try {
      const data = await apiFetch("/api/auth/verify-email/", {
        method: "POST",
        headers: { "Content-Type": "application/json" },
        body: JSON.stringify({ email: form.email.value, otp: form.otp.value }),
      });
      form.reset();
      switchAuthTab("login");
      showBanner(banner, data.detail, "success");
    } catch (err) {
      showBanner(banner, err.message, "error");
    }
  });

  document.getElementById("upload-form").addEventListener("submit", async (e) => {
    e.preventDefault();
    clearBanner(banner);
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
      showBanner(banner, "Resume uploaded and queued for processing.", "success");
      await loadResumes();
    } catch (err) {
      showBanner(banner, err.message, "error");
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
      showBanner(banner, "Reviewed resume fields saved.", "success");
    } catch (err) {
      showBanner(banner, err.message, "error");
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
        banner,
        `Profile updated (updated fields: ${result.updated_fields.length}, skipped conflicts: ${result.skipped_existing.length}).`,
        "success"
      );
      const extraction = await apiFetch(`/api/resumes/${state.activeResumeId}/extraction/`);
      renderReviewAlerts(extraction);
      if (state.activeAnalysisResume && state.activeAnalysisResume.id === state.activeResumeId) {
        await fetchAndRenderAnalysis(state.activeAnalysisResume, { scroll: false });
      }
    } catch (err) {
      showBanner(banner, err.message, "error");
    }
  });

  async function startAnalysis(resume, { refresh = false } = {}) {
    clearBanner(banner);
    state.activeAnalysisResume = resume;
    try {
      const intel = await apiFetch(`/api/resumes/${resume.id}/analysis/`, {
        method: "POST",
        headers: { "Content-Type": "application/json" },
        body: JSON.stringify({ refresh }),
      });
      renderAnalysisPanel(resume, intel);
      analysisPanel.classList.remove("hidden");
      analysisPanel.scrollIntoView({ behavior: "smooth" });
      showBanner(
        banner,
        intel.status === "completed" ? "Loaded AI resume analysis." : "AI resume analysis queued.",
        "info"
      );
      await loadResumes({ quiet: true });
    } catch (err) {
      showBanner(banner, err.message, "error");
    }
  }

  async function openAnalysis(resume) {
    state.activeAnalysisResume = resume;
    await fetchAndRenderAnalysis(resume, { scroll: true });
  }

  async function fetchAndRenderAnalysis(resume, { scroll = false } = {}) {
    try {
      const intel = await apiFetch(`/api/resumes/${resume.id}/analysis/`);
      renderAnalysisPanel(resume, intel);
      analysisPanel.classList.remove("hidden");
      if (scroll) analysisPanel.scrollIntoView({ behavior: "smooth" });
    } catch (err) {
      showBanner(banner, err.message, "error");
    }
  }

  function closeAnalysis() {
    state.activeAnalysisResume = null;
    analysisPanel.classList.add("hidden");
    analysisMetaEl.textContent = "";
    analysisStatusBox.textContent = "";
    analysisContentEl.textContent = "";
  }

  function makeBox(title, bodyNodes) {
    const box = el("div", { className: "detail-box" }, [el("h3", { textContent: title })]);
    bodyNodes.forEach((n) => {
      if (n) box.appendChild(n);
    });
    return box;
  }

  function makeBulletList(items, emptyText, renderFn) {
    if (!items || !items.length) {
      return el("p", { className: "muted", textContent: emptyText });
    }
    const ul = el("ul", { className: "plain-list" });
    items.forEach((item) => ul.appendChild(renderFn ? renderFn(item) : el("li", { textContent: String(item) })));
    return ul;
  }

  function renderSkillGroup(label, entries) {
    if (!entries || !entries.length) return null;
    const chips = el(
      "div",
      { className: "chip-list" },
      entries.map((entry) => el("span", { className: "chip", title: entry.evidence || "", textContent: entry.name }))
    );
    return el("div", {}, [el("div", { className: "meta-kv-label", textContent: label }), chips]);
  }

  function renderAnalysisPanel(resume, intel) {
    document.getElementById("analysis-heading").textContent = `Resume Intelligence: ${resume.title}`;
    analysisMetaEl.textContent = "";
    analysisStatusBox.textContent = "";
    analysisContentEl.textContent = "";

    analysisMetaEl.appendChild(
      el("span", { className: `badge ${statusBadgeClass(intel.status)}` }, [
        el("span", { className: "status-dot" }),
        intel.status,
      ])
    );
    if (intel.is_stale) {
      analysisMetaEl.appendChild(el("span", { className: "badge badge--stale", textContent: "Content changed — refresh recommended" }));
    }
    if (intel.ai_provider) {
      analysisMetaEl.appendChild(
        el("span", { className: "badge", textContent: `${intel.ai_provider} · ${intel.ai_model || "default"}` })
      );
    }
    if (intel.cache_hit) {
      analysisMetaEl.appendChild(el("span", { className: "badge badge--informational", textContent: "Cache hit" }));
    }

    refreshAnalysisBtn.disabled = ["pending", "processing"].includes(intel.status);

    if (["pending", "processing"].includes(intel.status)) {
      analysisStatusBox.appendChild(
        el("div", {
          className: "banner banner--info",
          textContent: "AI analysis is running in the background. This view updates automatically once completed.",
        })
      );
      return;
    }

    if (intel.status === "failed") {
      analysisStatusBox.appendChild(
        el("div", {
          className: "banner banner--error",
          textContent: intel.error_message || "Resume AI analysis failed. Click Refresh Analysis to retry.",
        })
      );
      return;
    }

    if (intel.status === "stale" || intel.is_stale) {
      analysisStatusBox.appendChild(
        el("div", {
          className: "banner banner--warning",
          textContent:
            intel.error_message ||
            "Previous resume analysis was invalidated because resume content changed. Click Refresh Analysis to run current analysis.",
        })
      );
      return;
    }

    const data = intel.analysis_data || {};
    const explicit = data.explicit_findings || {};
    const obs = data.ai_observations || {};
    const cmp = intel.profile_comparison || {};

    analysisStatusBox.appendChild(
      el("div", {
        className: "banner banner--warning",
        textContent:
          "AI observations and extracted insights never auto-edit your verified Candidate Profile. Confirm verified changes via Review & Confirm.",
      })
    );
    if (data.evidence_warnings && data.evidence_warnings.length) {
      analysisStatusBox.appendChild(
        el("div", {
          className: "banner banner--info",
          textContent: `Evidence verification scrubbed ${data.evidence_warnings.length} unsupported quotation(s): ${data.evidence_warnings.map((w) => w.item).join(", ")}.`,
        })
      );
    }

    const obsGrid = el("div", { className: "analysis-grid" });
    obsGrid.appendChild(
      makeBox("AI Professional Summary & Completeness", [
        el("p", { textContent: obs.professional_summary || "No summary generated." }),
        obs.completeness_assessment
          ? el("div", { className: "muted" }, [
              el("strong", { textContent: `Completeness (${obs.completeness_assessment.level}): ` }),
              obs.completeness_assessment.notes || "",
            ])
          : null,
        obs.experience_summary ? el("p", { className: "muted", textContent: `Experience: ${obs.experience_summary}` }) : null,
        obs.project_summary ? el("p", { className: "muted", textContent: `Projects: ${obs.project_summary}` }) : null,
      ])
    );

    obsGrid.appendChild(
      makeBox("Strengths & Potential Gaps (AI Observations)", [
        el("strong", { textContent: "Technical Strengths" }),
        makeBulletList(obs.technical_strengths, "No strengths highlighted.", (s) =>
          el("li", {}, [
            el("span", { textContent: `${s.strength} ` }),
            el("span", { className: "badge", textContent: s.basis }),
            s.evidence ? el("span", { className: "evidence-quote", textContent: `Evidence: "${s.evidence}"` }) : null,
          ])
        ),
        el("strong", { textContent: "Potential Skill Gaps" }),
        makeBulletList(obs.potential_skill_gaps, "No obvious skill gaps identified."),
        el("strong", { textContent: "Improvement Suggestions" }),
        makeBulletList(obs.improvement_areas, "No improvement suggestions."),
      ])
    );
    analysisContentEl.appendChild(obsGrid);

    const techSkills = explicit.technical_skills || {};
    const skillsContent = [
      renderSkillGroup("Programming Languages", techSkills.programming_languages),
      renderSkillGroup("Frameworks & Libraries", techSkills.frameworks_libraries),
      renderSkillGroup("Databases", techSkills.databases),
      renderSkillGroup("Tools & Technologies", techSkills.tools_technologies),
      renderSkillGroup("Other Technical Skills", techSkills.other_skills),
    ].filter(Boolean);
    if (!skillsContent.length) {
      skillsContent.push(el("p", { className: "muted", textContent: "No explicit technical skills found." }));
    }

    const expIndicators = explicit.experience_indicators || {};
    const expContent = [
      el("div", { className: "muted" }, [
        `Stated experience: ${expIndicators.stated_experience || "Not specified"} · Estimated level: `,
        el("strong", { textContent: expIndicators.inferred_level || "unknown" }),
        " (AI estimate)",
      ]),
      makeBulletList(explicit.work_experience, "No work experience entries extracted.", (w) =>
        el("li", {}, [
          el("strong", { textContent: `${w.role || "Role"} — ${w.company || "Company"}` }),
          w.duration ? el("span", { className: "muted", textContent: ` (${w.duration})` }) : null,
          w.evidence ? el("span", { className: "evidence-quote", textContent: `"${w.evidence}"` }) : null,
        ])
      ),
      explicit.internships && explicit.internships.length
        ? el("strong", { textContent: "Internships" })
        : null,
      explicit.internships && explicit.internships.length
        ? makeBulletList(explicit.internships, "", (i) =>
            el("li", { textContent: `${i.role || "Intern"} — ${i.company || ""} ${i.duration ? `(${i.duration})` : ""}` })
          )
        : null,
    ].filter(Boolean);

    const findingsGrid = el("div", { className: "analysis-grid" }, [
      makeBox("Extracted Technical Skills (Explicit Findings)", skillsContent),
      makeBox("Work History & Experience Level", expContent),
    ]);
    analysisContentEl.appendChild(findingsGrid);

    const projectItems = [...(explicit.professional_projects || []), ...(explicit.academic_projects || [])];
    const projectsEducationGrid = el("div", { className: "analysis-grid" }, [
      makeBox("Projects & Domain Knowledge", [
        makeBulletList(projectItems, "No projects extracted.", (p) =>
          el("li", {}, [
            el("strong", { textContent: p.title || "Project" }),
            p.summary ? el("span", { className: "muted", textContent: ` — ${p.summary}` }) : null,
          ])
        ),
        explicit.domain_knowledge && explicit.domain_knowledge.length
          ? el("div", { className: "muted", textContent: `Domains: ${explicit.domain_knowledge.join(", ")}` })
          : null,
      ]),
      makeBox("Education & Certifications", [
        makeBulletList(explicit.education, "No education entries extracted.", (ed) =>
          el("li", { textContent: `${ed.degree || "Degree"} ${ed.field_of_study ? `in ${ed.field_of_study} ` : ""}- ${ed.institution || "Institution"}` })
        ),
        explicit.certifications && explicit.certifications.length
          ? makeBulletList(explicit.certifications, "", (c) =>
              el("li", { textContent: `${c.name}${c.issuer ? ` (${c.issuer})` : ""}` })
            )
          : el("p", { className: "muted", textContent: "No certifications extracted." }),
      ]),
    ]);
    analysisContentEl.appendChild(projectsEducationGrid);

    const formatCmpItem = (entry) => el("li", { textContent: `[${entry.section}] ${entry.item}` });
    const cmpGrid = el("div", { className: "analysis-grid" }, [
      makeBox("Profile Comparison: Verified vs. Resume", [
        cmp.has_verified_profile
          ? null
          : el("div", { className: "banner banner--info", textContent: "No Candidate Profile created yet. Items below are missing from your profile." }),
        el("strong", { textContent: "Matching verified items" }),
        makeBulletList(cmp.matching, "No matching items found yet.", formatCmpItem),
        el("strong", { textContent: "In resume — missing from profile (requires confirmation)" }),
        makeBulletList(cmp.in_resume_missing_from_profile, "No missing profile items detected.", formatCmpItem),
        el("strong", { textContent: "In verified profile — absent from this resume" }),
        makeBulletList(cmp.in_profile_absent_from_resume, "All verified profile items appear covered.", formatCmpItem),
      ]),
      makeBox("Conflicts & Clarification Required", [
        el("strong", { textContent: "Conflicts with verified profile" }),
        makeBulletList(cmp.conflicts, "No conflicts detected.", (c) =>
          el("li", { textContent: `${c.field}: Profile="${c.profile_value}" vs Resume="${c.resume_value}"` })
        ),
        el("strong", { textContent: "Needs user confirmation / clarification" }),
        makeBulletList(cmp.requires_clarification, "No unresolved clarifications flagged.", (q) =>
          el("li", { textContent: `[${q.section}] ${q.item} — ${q.reason}` })
        ),
      ]),
    ]);
    analysisContentEl.appendChild(cmpGrid);
  }

  refreshAnalysisBtn.addEventListener("click", () => {
    if (state.activeAnalysisResume) startAnalysis(state.activeAnalysisResume, { refresh: true });
  });
  document.getElementById("analysis-to-review-btn").addEventListener("click", () => {
    if (state.activeAnalysisResume) openReview(state.activeAnalysisResume);
  });
  document.getElementById("close-analysis-btn").addEventListener("click", closeAnalysis);

  checkSession();
})();
