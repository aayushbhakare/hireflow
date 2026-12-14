"use strict";

(function () {
  const { apiFetch, showBanner, clearBanner, el, confirmModal, initSession } = window.HireFlow;

  const state = {
    activeId: null,
    pollTimer: null,
  };

  const banner = document.getElementById("status-banner");
  const authGate = document.getElementById("auth-gate");
  const workspace = document.getElementById("jd-workspace");
  const userEmailEl = document.getElementById("jd-user-email");
  const form = document.getElementById("jd-form");
  const rawInput = document.getElementById("jd-raw-input");
  const charCountEl = document.getElementById("jd-char-count");
  const submitBtn = document.getElementById("jd-submit-btn");
  const listEl = document.getElementById("jd-list");
  const loadingEl = document.getElementById("jd-loading");
  const emptyEl = document.getElementById("jd-empty");
  const detailPanel = document.getElementById("jd-detail-panel");
  const detailTitle = document.getElementById("jd-detail-title");
  const detailSubtitle = document.getElementById("jd-detail-subtitle");
  const detailBadges = document.getElementById("jd-detail-badges");
  const detailStatusBox = document.getElementById("jd-detail-status-box");
  const detailBody = document.getElementById("jd-detail-body");
  const reanalyzeBtn = document.getElementById("jd-reanalyze-btn");

  function statusBadgeClass(value) {
    if (value === "completed") return "badge--completed";
    if (value === "failed") return "badge--failed";
    return "badge--processing";
  }

  function classificationBadgeClass(value) {
    if (value === "mandatory") return "badge--mandatory";
    if (value === "preferred") return "badge--preferred_req";
    if (value === "informational") return "badge--informational";
    return "badge--unknown";
  }

  function makeClassBadge(label) {
    return el("span", { className: `badge ${classificationBadgeClass(label)}`, textContent: label || "unknown" });
  }

  function stopPolling() {
    if (state.pollTimer !== null) {
      clearInterval(state.pollTimer);
      state.pollTimer = null;
    }
  }

  function updatePolling(items) {
    const active = items.some((item) => ["pending", "processing"].includes(item.status));
    if (active && state.pollTimer === null) {
      state.pollTimer = setInterval(() => loadAnalyses({ quiet: true }), 2000);
    } else if (!active) {
      stopPolling();
    }
  }

  function updateCharCount() {
    const count = rawInput.value.length;
    charCountEl.textContent = `${count.toLocaleString()} / 25,000 characters`;
  }

  async function loadAnalyses({ quiet = false } = {}) {
    if (!quiet) loadingEl.classList.remove("hidden");
    try {
      const items = await apiFetch("/api/jobs/analyses/");
      renderList(items);
      updatePolling(items);
      if (state.activeId && items.some((i) => i.id === state.activeId)) {
        await openDetail(state.activeId, { scroll: false });
      }
    } catch (err) {
      showBanner(banner, err.message, "error");
    } finally {
      loadingEl.classList.add("hidden");
    }
  }

  function renderList(items) {
    listEl.textContent = "";
    emptyEl.classList.toggle("hidden", items.length > 0);

    items.forEach((item) => {
      const title = item.title_hint || "Untitled Job Description";
      const subtitleParts = [item.company_hint || "Company unspecified", `Source: ${item.source_type}`];
      if (item.ai_provider) subtitleParts.push(`${item.ai_provider}`);

      const badges = el("div", { className: "badge-row" }, [
        el("span", { className: `badge ${statusBadgeClass(item.status)}` }, [
          el("span", { className: "status-dot" }),
          item.status,
        ]),
      ]);
      if (item.cache_hit) {
        badges.appendChild(el("span", { className: "badge badge--informational", textContent: "Cached" }));
      }

      const actions = el("div", { className: "entry-actions" }, [
        el("button", {
          type: "button",
          className: "btn btn-primary btn-sm",
          textContent: "View Breakdown",
          onClick: () => openDetail(item.id, { scroll: true }),
        }),
        el("button", {
          type: "button",
          className: "btn btn-secondary btn-sm",
          textContent: item.status === "failed" ? "Retry" : "Re-analyze",
          onClick: () => retryAnalysis(item.id),
        }),
        el("button", {
          type: "button",
          className: "btn btn-danger btn-sm",
          textContent: "Delete",
          onClick: () => deleteAnalysis(item),
        }),
      ]);

      const card = el("article", { className: "entry-card" }, [
        el("div", { className: "entry-card-top" }, [
          el("div", {}, [
            el("div", { className: "entry-title", textContent: title }),
            el("div", { className: "muted", textContent: subtitleParts.join(" · ") }),
          ]),
          badges,
        ]),
        item.error_message ? el("p", { className: "muted", textContent: `Error: ${item.error_message}` }) : null,
        actions,
      ]);

      listEl.appendChild(card);
    });
  }

  async function openDetail(analysisId, { scroll = true } = {}) {
    try {
      const detail = await apiFetch(`/api/jobs/analyses/${analysisId}/`);
      state.activeId = detail.id;
      renderDetail(detail);
      detailPanel.classList.remove("hidden");
      if (scroll) detailPanel.scrollIntoView({ behavior: "smooth" });
    } catch (err) {
      showBanner(banner, err.message, "error");
    }
  }

  function closeDetail() {
    state.activeId = null;
    detailPanel.classList.add("hidden");
    detailBadges.textContent = "";
    detailStatusBox.textContent = "";
    detailBody.textContent = "";
  }

  async function retryAnalysis(analysisId) {
    clearBanner(banner);
    try {
      const detail = await apiFetch(`/api/jobs/analyses/${analysisId}/retry/`, { method: "POST" });
      state.activeId = detail.id;
      renderDetail(detail);
      detailPanel.classList.remove("hidden");
      showBanner(banner, "Job description analysis queued.", "info");
      await loadAnalyses({ quiet: true });
    } catch (err) {
      showBanner(banner, err.message, "error");
    }
  }

  async function deleteAnalysis(item) {
    const confirmed = await confirmModal({
      title: "Delete Job Analysis",
      message: `Remove "${item.title_hint || "Untitled Job Description"}" from your saved analyses?`,
      confirmLabel: "Delete",
      danger: true,
    });
    if (!confirmed) return;

    try {
      await apiFetch(`/api/jobs/analyses/${item.id}/`, { method: "DELETE" });
      if (state.activeId === item.id) closeDetail();
      showBanner(banner, "Job analysis removed.", "success");
      await loadAnalyses();
    } catch (err) {
      showBanner(banner, err.message, "error");
    }
  }

  function kvItem(label, value, extraBadge) {
    return el("div", { className: "meta-kv-item" }, [
      el("span", { className: "meta-kv-label", textContent: label }),
      el("span", { className: "meta-kv-value", textContent: value || "Unknown" }),
      extraBadge || null,
    ]);
  }

  function makeClassifiedListBox(title, groups) {
    const box = el("div", { className: "detail-box" }, [el("h3", { textContent: title })]);
    let hasItems = false;

    groups.forEach(([groupLabel, items, textKey, fixedClass]) => {
      if (!items || !items.length) return;
      hasItems = true;
      box.appendChild(el("strong", { textContent: groupLabel }));
      const ul = el("ul", { className: "plain-list" });
      items.forEach((item) => {
        const label = item[textKey] || item.name || item.text || "";
        const cls = fixedClass || item.classification || "unknown";
        ul.appendChild(
          el("li", {}, [
            el("span", { textContent: `${label} ` }),
            makeClassBadge(cls),
            item.evidence ? el("span", { className: "evidence-quote", textContent: `Evidence: "${item.evidence}"` }) : null,
          ])
        );
      });
      box.appendChild(ul);
    });

    if (!hasItems) {
      box.appendChild(el("p", { className: "muted", textContent: "No explicit items extracted in this category." }));
    }
    return box;
  }

  function renderDetail(detail) {
    const data = detail.structured_data || {};
    const jobInfo = data.job_info || {};
    const tech = data.technical_requirements || {};
    const other = data.other_requirements || {};
    const unknowns = data.unknown_fields || [];

    detailTitle.textContent = detail.title_hint || jobInfo.job_title || "Job Description Breakdown";
    detailSubtitle.textContent =
      detail.company_hint || jobInfo.company_name || "Company not explicitly stated in job description";

    detailBadges.textContent = "";
    detailStatusBox.textContent = "";
    detailBody.textContent = "";

    detailBadges.appendChild(
      el("span", { className: `badge ${statusBadgeClass(detail.status)}` }, [
        el("span", { className: "status-dot" }),
        detail.status,
      ])
    );
    detailBadges.appendChild(el("span", { className: "badge", textContent: `Source: ${detail.source_type}` }));
    if (detail.ai_provider) {
      detailBadges.appendChild(el("span", { className: "badge", textContent: `${detail.ai_provider} · ${detail.ai_model || "default"}` }));
    }
    if (detail.cache_hit) {
      detailBadges.appendChild(el("span", { className: "badge badge--informational", textContent: "Cached" }));
    }

    reanalyzeBtn.disabled = ["pending", "processing"].includes(detail.status);

    if (["pending", "processing"].includes(detail.status)) {
      detailStatusBox.appendChild(
        el("div", {
          className: "banner banner--info",
          textContent: "Job description analysis is running in the background and updates automatically.",
        })
      );
      return;
    }

    if (detail.status === "failed") {
      detailStatusBox.appendChild(
        el("div", {
          className: "banner banner--error",
          textContent: detail.error_message || "Analysis failed. Click Re-analyze to try again.",
        })
      );
      return;
    }

    if (data.evidence_warnings && data.evidence_warnings.length) {
      detailStatusBox.appendChild(
        el("div", {
          className: "banner banner--warning",
          textContent: `Evidence verification scrubbed ${data.evidence_warnings.length} unsupported quotation(s): ${data.evidence_warnings.map((w) => w.item).join(", ")}.`,
        })
      );
    }

    const salary = jobInfo.salary_range || {};
    const empType = jobInfo.employment_type || {};
    const workMode = jobInfo.work_arrangement || {};
    const expReq = jobInfo.experience_requirement || {};

    const infoBox = el("div", { className: "detail-box" }, [
      el("h3", { textContent: "Job Information" }),
      jobInfo.description_summary ? el("p", { textContent: jobInfo.description_summary }) : null,
      el("div", { className: "meta-kv" }, [
        kvItem("Role Title", jobInfo.job_title || "Unknown"),
        kvItem("Company", jobInfo.company_name || "Unknown"),
        kvItem("Location (filter metadata only)", jobInfo.location || "Unknown"),
        kvItem(
          "Compensation",
          salary.status === "stated" && salary.text ? salary.text : "Unknown / Not disclosed",
          makeClassBadge(salary.status === "stated" ? "informational" : "unknown")
        ),
        kvItem("Employment Type", (empType.value || "unknown").replace(/_/g, " ")),
        kvItem("Work Arrangement", workMode.value || "unknown"),
        kvItem(
          "Experience Required",
          expReq.summary || "Unknown",
          expReq.classification ? makeClassBadge(expReq.classification) : null
        ),
        kvItem("Seniority Level", other.seniority_level || "unknown"),
        kvItem("Domain / Industry", other.domain_industry || "Unknown"),
      ]),
    ]);
    detailBody.appendChild(infoBox);

    const grids = el("div", { className: "analysis-grid" }, [
      makeClassifiedListBox("Technical Requirements", [
        ["Programming Languages", tech.programming_languages, "name"],
        ["Frameworks & Libraries", tech.frameworks, "name"],
        ["Databases", tech.databases, "name"],
        ["Tools & Platforms", tech.tools, "name"],
        ["Required Technical Skills", tech.required_skills, "name", "mandatory"],
        ["Preferred Technical Skills", tech.preferred_skills, "name", "preferred"],
      ]),
      makeClassifiedListBox("Responsibilities, Qualifications & Conditions", [
        ["Responsibilities", other.responsibilities, "text"],
        ["Required Qualifications", other.required_qualifications, "text"],
        ["Preferred Qualifications", other.preferred_qualifications, "text"],
        ["Education Requirements", jobInfo.education_requirements, "requirement"],
        ["Certifications", other.certifications, "name"],
        ["Additional Conditions", other.additional_conditions, "text"],
      ]),
    ]);
    detailBody.appendChild(grids);

    const unknownBox = el("div", { className: "detail-box", style: "margin-top: 1rem;" }, [
      el("h3", { textContent: "Missing or Unknown Information" }),
      unknowns.length
        ? el(
            "div",
            { className: "chip-list" },
            unknowns.map((field) => el("span", { className: "badge badge--unknown", textContent: field }))
          )
        : el("p", { className: "muted", textContent: "All core job fields were stated in the posting." }),
    ]);
    detailBody.appendChild(unknownBox);
  }

  rawInput.addEventListener("input", updateCharCount);
  document.getElementById("jd-refresh-list-btn").addEventListener("click", () => loadAnalyses());
  document.getElementById("jd-close-detail-btn").addEventListener("click", closeDetail);
  reanalyzeBtn.addEventListener("click", () => {
    if (state.activeId) retryAnalysis(state.activeId);
  });

  form.addEventListener("submit", async (e) => {
    e.preventDefault();
    clearBanner(banner);
    const payload = {
      title_hint: form.elements.title_hint.value.trim(),
      company_hint: form.elements.company_hint.value.trim(),
      raw_description: form.elements.raw_description.value,
      refresh: form.elements.refresh.checked,
    };
    submitBtn.disabled = true;
    submitBtn.textContent = "Submitting...";
    try {
      const result = await apiFetch("/api/jobs/analyses/", {
        method: "POST",
        headers: { "Content-Type": "application/json" },
        body: JSON.stringify(payload),
      });
      state.activeId = result.id;
      renderDetail(result);
      detailPanel.classList.remove("hidden");
      showBanner(
        banner,
        result.status === "completed" ? "Loaded existing analysis for this description." : "Job description queued for AI analysis.",
        "info"
      );
      await loadAnalyses({ quiet: true });
    } catch (err) {
      showBanner(banner, err.message, "error");
    } finally {
      submitBtn.disabled = false;
      submitBtn.textContent = "Analyze Job Description";
    }
  });

  initSession()
    .then(async (user) => {
      if (!user) {
        authGate.classList.remove("hidden");
        workspace.classList.add("hidden");
        return;
      }
      userEmailEl.textContent = `Account: ${user.email}`;
      authGate.classList.add("hidden");
      workspace.classList.remove("hidden");
      updateCharCount();
      await loadAnalyses();
    })
    .catch((err) => {
      authGate.classList.remove("hidden");
      showBanner(banner, err.message, "error");
    });
})();
