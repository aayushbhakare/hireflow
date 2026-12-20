"use strict";

(function () {
  const { apiFetch, showBanner, clearBanner, el, safeExternalUrl, openCustomModal, initSession } = window.HireFlow;

  const workspace = document.getElementById("prepare-workspace");
  const authGate = document.getElementById("auth-gate");
  const banner = document.getElementById("status-banner");
  const staleBanner = document.getElementById("prep-stale-banner");
  const jobId = workspace ? workspace.dataset.jobId : "";

  const signinLink = document.getElementById("signin-next-link");
  if (signinLink && jobId) {
    signinLink.href = `/login/?next=/jobs/${jobId}/prepare/`;
  }

  const runPrepBtn = document.getElementById("run-prepare-btn");
  const runRecBtn = document.getElementById("run-rec-btn");
  const selectedResumeSelect = document.getElementById("selected-resume-select");
  const saveResumeBtn = document.getElementById("save-resume-choice-btn");
  const confirmPortalBtn = document.getElementById("confirm-portal-resume-btn");
  const generateTailoredBtn = document.getElementById("generate-tailored-btn");
  const saveFieldsBtn = document.getElementById("save-fields-btn");
  const addQuestionForm = document.getElementById("add-question-form");

  const state = {
    prep: null,
    rec: null,
    tailoredVersions: [],
    execution: null,
    pollTimer: null,
  };

  function statusBadgeClass(statusVal) {
    if (["ready", "completed", "approved", "verified", "user_confirmed", "recommended", "match", "confirmed", "supported"].includes(statusVal)) {
      return "badge--completed";
    }
    if (["blocked", "failed", "rejected", "conflicting", "mismatch", "no_suitable_resume", "unsupported"].includes(statusVal)) {
      return "badge--failed";
    }
    if (["processing", "pending", "not_started", "needs_approval", "drafted", "proposed", "queued", "executing", "awaiting_authorization", "assisted"].includes(statusVal)) {
      return "badge--processing";
    }
    if (["not_applicable", "skipped"].includes(statusVal)) {
      return "badge--informational";
    }
    return "badge--unknown";
  }

  function labelize(val) {
    return val ? String(val).replace(/_/g, " ") : "Unknown";
  }

  function stopPolling() {
    if (state.pollTimer !== null) {
      clearInterval(state.pollTimer);
      state.pollTimer = null;
    }
  }

  function shouldPoll() {
    const pBusy = state.prep && ["not_started", "processing"].includes(state.prep.effective_status);
    const rBusy = state.rec && ["pending", "processing"].includes(state.rec.effective_status);
    const tBusy = state.tailoredVersions.some((t) => ["pending", "processing"].includes(t.status));
    const eBusy = state.execution && ["queued", "executing"].includes(state.execution.status);
    return Boolean(pBusy || rBusy || tBusy || eBusy);
  }

  function syncPolling() {
    if (shouldPoll() && state.pollTimer === null) {
      state.pollTimer = setInterval(() => loadAll({ quiet: true }), 800);
    } else if (!shouldPoll()) {
      stopPolling();
    }
  }

  async function waitForSettled(maxTicks = 12, delayMs = 250) {
    for (let i = 0; i < maxTicks; i += 1) {
      await loadAll({ quiet: true });
      if (!shouldPoll()) return;
      await new Promise((resolve) => setTimeout(resolve, delayMs));
    }
  }

  function renderTopStats() {
    const prep = state.prep;
    const rec = state.rec || (prep ? prep.recommendation_detail : null);

    if (prep && prep.job_detail) {
      const jd = prep.job_detail;
      document.getElementById("prep-job-title").textContent = `${jd.title} — Preparation`;
      document.getElementById("prep-job-subtitle").textContent = [
        jd.company_name || "Company unknown",
        jd.location || "Location unspecified",
        `Source: ${labelize(jd.primary_source)}`,
        `Destination: ${labelize(jd.destination_type)}`,
      ].join(" · ");
    }

    const prepStatus = prep ? prep.effective_status : "not_started";
    document.getElementById("stat-prep-status").textContent = labelize(prepStatus);
    document.getElementById("stat-prep-meta").textContent =
      prep && prep.prepared_at
        ? `Updated ${new Date(prep.prepared_at).toLocaleString()}`
        : "Run Prepare Package to inspect readiness";

    if (rec && rec.recommended_resume_title) {
      document.getElementById("stat-rec-resume").textContent = rec.recommended_resume_title;
      document.getElementById("stat-rec-score").textContent = `Fit ${Number(rec.fit_score || 0).toFixed(0)}/100 (location excluded)`;
    } else if (rec && rec.outcome === "no_suitable_resume") {
      document.getElementById("stat-rec-resume").textContent = "No suitable resume";
      document.getElementById("stat-rec-score").textContent = "Below suitability threshold";
    } else {
      document.getElementById("stat-rec-resume").textContent = "Pending";
      document.getElementById("stat-rec-score").textContent = "Location excluded from scoring";
    }

    const pComp = prep ? prep.portal_comparison || {} : {};
    document.getElementById("stat-portal-state").textContent = labelize(pComp.comparison_result || pComp.portal_resume_state || "unknown");
    document.getElementById("stat-portal-meta").textContent = pComp.portal_label || "Portal state not inspected";

    const pendingTotal = prep
      ? (prep.blockers || []).length +
        (prep.missing_items || []).length +
        (prep.conflicts || []).length +
        (prep.required_approvals || []).length
      : 0;
    document.getElementById("stat-pending-count").textContent = String(pendingTotal);

    if (prep && prep.is_stale) {
      staleBanner.textContent = `Preparation is stale (${(prep.stale_reasons || []).join("; ")}). Click 'Prepare / Refresh Package' to re-evaluate.`;
      staleBanner.classList.remove("hidden");
    } else {
      staleBanner.classList.add("hidden");
    }
  }

  function renderReadiness() {
    const badgesEl = document.getElementById("prep-status-badges");
    const alertsEl = document.getElementById("readiness-alerts");
    const listEl = document.getElementById("readiness-checklist");
    badgesEl.textContent = "";
    alertsEl.textContent = "";
    listEl.textContent = "";

    const prep = state.prep;
    if (!prep) {
      listEl.appendChild(el("div", { className: "empty-state", textContent: "Click 'Prepare / Refresh Package' above to run Phase 9 readiness checks." }));
      return;
    }

    badgesEl.appendChild(
      el("span", { className: `badge ${statusBadgeClass(prep.effective_status)}`, textContent: labelize(prep.effective_status) })
    );
    if (prep.use_tailored_resume && prep.tailored_resume_detail) {
      badgesEl.appendChild(el("span", { className: "badge badge--preferred", textContent: `Using tailored v${prep.tailored_resume_detail.version_number}` }));
    } else if (prep.selected_resume_title) {
      badgesEl.appendChild(el("span", { className: "badge badge--informational", textContent: `Resume: ${prep.selected_resume_title}` }));
    }

    const alertGroups = [
      { items: prep.blockers || [], cls: "banner--error", prefix: "Blocker" },
      { items: prep.conflicts || [], cls: "banner--warning", prefix: "Conflict" },
      { items: prep.missing_items || [], cls: "banner--warning", prefix: "Missing" },
      { items: prep.required_approvals || [], cls: "banner--info", prefix: "Approval needed" },
    ];
    alertGroups.forEach(({ items, cls, prefix }) => {
      items.forEach((msg) => {
        alertsEl.appendChild(el("div", { className: `banner ${cls}`, textContent: `${prefix}: ${msg}` }));
      });
    });

    (prep.readiness_checklist || []).forEach((item) => {
      listEl.appendChild(
        el("div", { className: "checklist-row" }, [
          el("div", {}, [
            el("div", { className: "entry-title", textContent: item.label }),
            el("div", { className: "muted", textContent: item.detail || "" }),
          ]),
          el("span", {
            className: `badge ${item.passed ? "badge--completed" : "badge--unknown"}`,
            textContent: item.passed ? "Passed" : "Pending",
          }),
        ])
      );
    });
  }

  function renderRecommendation() {
    const container = document.getElementById("recommendation-container");
    container.textContent = "";

    const prep = state.prep;
    const rec = state.rec || (prep ? prep.recommendation_detail : null);

    selectedResumeSelect.textContent = "";
    const resumes = prep ? prep.available_resumes || [] : [];
    if (!resumes.length) {
      selectedResumeSelect.appendChild(el("option", { value: "", textContent: "No resumes uploaded" }));
      saveResumeBtn.disabled = true;
    } else {
      selectedResumeSelect.appendChild(el("option", { value: "", textContent: "Choose completed resume..." }));
      resumes.forEach((r) => {
        const suffix = r.processing_status === "completed" ? (r.is_preferred ? " (Preferred)" : "") : ` (${r.processing_status})`;
        const opt = el("option", { value: r.id, textContent: `${r.title}${suffix}` });
        if (r.processing_status !== "completed") opt.disabled = true;
        selectedResumeSelect.appendChild(opt);
      });
      if (prep && prep.selected_resume_id) {
        selectedResumeSelect.value = prep.selected_resume_id;
      }
      saveResumeBtn.disabled = !prep;
    }

    if (!rec) {
      container.appendChild(el("div", { className: "empty-state", textContent: "No resume recommendation generated yet." }));
      return;
    }

    if (rec.effective_status === "pending" || rec.effective_status === "processing") {
      container.appendChild(el("div", { className: "banner banner--info", textContent: `Evaluating resumes in background (${rec.effective_status})...` }));
      return;
    }

    const headerRow = el("div", { className: "badge-row" }, [
      el("span", { className: `badge ${statusBadgeClass(rec.outcome)}`, textContent: labelize(rec.outcome) }),
      rec.fit_score !== null && rec.fit_score !== undefined
        ? el("span", { className: "badge badge--preferred", textContent: `Fit Score: ${Number(rec.fit_score).toFixed(1)}/100` })
        : null,
      rec.has_unverified_warnings
        ? el("span", { className: "badge badge--unknown", textContent: "Unverified extraction / warnings" })
        : null,
    ]);
    container.appendChild(headerRow);
    container.appendChild(el("p", { textContent: rec.recommendation_explanation || "" }));

    if ((rec.unverified_warnings || []).length) {
      const warnBox = el("div", { className: "banner banner--warning" }, [
        el("strong", { textContent: "Unverified information warnings: " }),
        document.createTextNode(rec.unverified_warnings.join(" | ")),
      ]);
      container.appendChild(warnBox);
    }

    const factorEntries = Object.entries(rec.factor_scores || {});
    if (factorEntries.length) {
      const fTable = el("table", { className: "data-table" }, [
        el("thead", {}, [
          el("tr", {}, [
            el("th", { textContent: "Factor" }),
            el("th", { textContent: "Awarded / Max" }),
            el("th", { textContent: "Match" }),
          ]),
        ]),
        el(
          "tbody",
          {},
          factorEntries.map(([, val]) =>
            el("tr", {}, [
              el("td", { textContent: val.label }),
              el("td", { textContent: `${val.awarded_points} / ${val.max_weight}` }),
              el("td", { textContent: `${Math.round((val.match_ratio || 0) * 100)}%` }),
            ])
          )
        ),
      ]);
      container.appendChild(el("div", { className: "table-wrap" }, [fTable]));
    }

    const alts = rec.alternatives || [];
    if (alts.length) {
      const aTable = el("table", { className: "data-table" }, [
        el("thead", {}, [
          el("tr", {}, [
            el("th", { textContent: "Resume" }),
            el("th", { textContent: "Fit Score" }),
            el("th", { textContent: "Reviewed" }),
            el("th", { textContent: "Comparison Notes" }),
          ]),
        ]),
        el(
          "tbody",
          {},
          alts.map((a) =>
            el("tr", {}, [
              el("td", { textContent: `${a.title}${a.is_preferred ? " (Preferred)" : ""}` }),
              el("td", { textContent: a.fit_score !== null && a.fit_score !== undefined ? `${Number(a.fit_score).toFixed(1)}` : "Excluded" }),
              el("td", { textContent: a.eligible_for_recommendation ? (a.is_reviewed ? "Yes" : "Unreviewed") : labelize(a.processing_status) }),
              el("td", { textContent: a.difference_summary || a.reason || "" }),
            ])
          )
        ),
      ]);
      container.appendChild(el("div", { className: "table-wrap" }, [aTable]));
    }
  }

  function openConfirmPortalResumeModal(pComp) {
    if (!pComp || !pComp.portal_connection_id) return;
    const resumes = (state.prep && state.prep.available_resumes) || [];

    openCustomModal({
      title: `Confirm Portal Resume — ${pComp.portal_label}`,
      renderBody: (body, close) => {
        const errBox = el("div", { className: "banner banner--error hidden" });
        const form = el("form", { className: "stack-form" });

        const statusSelect = el("select", { name: "status" }, [
          el("option", { value: "known", textContent: "Known — uploaded on portal profile" }),
          el("option", { value: "not_applicable", textContent: "Not applicable — per-application upload" }),
          el("option", { value: "unknown", textContent: "Still unknown" }),
        ]);
        statusSelect.value = pComp.portal_resume_state === "not_applicable" ? "not_applicable" : "known";

        const libSelect = el("select", { name: "matched_library_resume_id" }, [
          el("option", { value: "", textContent: "Not linked / different file" }),
          ...resumes.map((r) => el("option", { value: r.id, textContent: r.title })),
        ]);
        if (pComp.matched_library_resume_id) libSelect.value = pComp.matched_library_resume_id;

        const nameInput = el("input", {
          type: "text",
          name: "detected_resume_name",
          maxLength: "255",
          value: pComp.detected_resume_name || pComp.recommended_resume_title || "",
          placeholder: "Exact resume filename/title shown on portal",
        });
        const notesInput = el("input", {
          type: "text",
          name: "notes",
          maxLength: "400",
          placeholder: "Optional verification note",
        });

        form.appendChild(errBox);
        form.appendChild(el("p", { className: "muted", textContent: "HireFlow will never replace your portal resume automatically. Record accurately which resume currently sits on the portal." }));
        form.appendChild(el("label", {}, ["Portal state", statusSelect]));
        form.appendChild(el("label", {}, ["Matches HireFlow library resume", libSelect]));
        form.appendChild(el("label", {}, ["Resume title / filename visible on portal", nameInput]));
        form.appendChild(el("label", {}, ["Notes", notesInput]));

        const submitBtn = el("button", { type: "submit", className: "btn btn-primary", textContent: "Save Confirmation" });
        form.appendChild(
          el("div", { className: "hf-modal-actions" }, [
            el("button", { type: "button", className: "btn btn-secondary", textContent: "Cancel", onClick: () => close(null) }),
            submitBtn,
          ])
        );

        form.addEventListener("submit", async (e) => {
          e.preventDefault();
          clearBanner(errBox);
          submitBtn.disabled = true;
          try {
            await apiFetch(`/api/portals/${pComp.portal_connection_id}/resume-state/confirm/`, {
              method: "POST",
              headers: { "Content-Type": "application/json" },
              body: JSON.stringify({
                status: statusSelect.value,
                matched_library_resume_id: libSelect.value || null,
                detected_resume_name: nameInput.value.trim(),
                notes: notesInput.value.trim(),
              }),
            });
            await apiFetch(`/api/application-preparations/${state.prep.id}/refresh/`, {
              method: "POST",
              headers: { "Content-Type": "application/json" },
              body: JSON.stringify({}),
            });
            await waitForSettled();
            close(true);
            showBanner(banner, "Portal resume confirmation recorded and preparation refreshed.", "success");
          } catch (err) {
            showBanner(errBox, err.message, "error");
          } finally {
            submitBtn.disabled = false;
          }
        });
        body.appendChild(form);
      },
    });
  }

  function renderPortalComparison() {
    const container = document.getElementById("portal-comparison-container");
    container.textContent = "";

    const prep = state.prep;
    const pComp = prep ? prep.portal_comparison : null;
    if (!pComp || !Object.keys(pComp).length) {
      confirmPortalBtn.classList.add("hidden");
      container.appendChild(el("div", { className: "empty-state", textContent: "Portal resume comparison appears once preparation runs." }));
      return;
    }

    confirmPortalBtn.classList.toggle("hidden", !pComp.portal_connection_id);
    confirmPortalBtn.onclick = () => openConfirmPortalResumeModal(pComp);

    const grid = el("div", { className: "meta-kv" }, [
      el("div", { className: "meta-kv-item" }, [
        el("span", { className: "meta-kv-label", textContent: "Portal / Destination" }),
        el("span", { className: "meta-kv-value", textContent: pComp.portal_label || "Unconnected" }),
      ]),
      el("div", { className: "meta-kv-item" }, [
        el("span", { className: "meta-kv-label", textContent: "Portal Resume State" }),
        el("span", { className: `badge ${statusBadgeClass(pComp.portal_resume_state)}`, textContent: labelize(pComp.portal_resume_state) }),
      ]),
      el("div", { className: "meta-kv-item" }, [
        el("span", { className: "meta-kv-label", textContent: "Confirmed Portal Resume" }),
        el("span", { className: "meta-kv-value", textContent: pComp.matched_library_resume_title || pComp.detected_resume_name || "Unknown / Unconfirmed" }),
      ]),
      el("div", { className: "meta-kv-item" }, [
        el("span", { className: "meta-kv-label", textContent: "Comparison Outcome" }),
        el("span", { className: `badge ${statusBadgeClass(pComp.comparison_result)}`, textContent: labelize(pComp.comparison_result) }),
      ]),
      el("div", { className: "meta-kv-item" }, [
        el("span", { className: "meta-kv-label", textContent: "Source / Provenance" }),
        el("span", {
          className: "meta-kv-value",
          textContent: (pComp.provenance_label || labelize(pComp.source_method)) +
            (pComp.user_confirmed_at ? ` (${new Date(pComp.user_confirmed_at).toLocaleString()})` : ""),
        }),
      ]),
    ]);
    container.appendChild(grid);
    container.appendChild(el("p", { style: "margin-top: 0.75rem;", textContent: pComp.explanation || "" }));
  }

  function renderTailoredSection() {
    const container = document.getElementById("tailored-container");
    container.textContent = "";

    const versions = state.tailoredVersions || [];
    if (!versions.length) {
      container.appendChild(el("div", { className: "empty-state", textContent: "No tailored proposal generated yet. Your recommended library resume can be used directly." }));
      return;
    }

    const latest = versions[0];
    if (latest.status === "pending" || latest.status === "processing") {
      container.appendChild(el("div", { className: "banner banner--info", textContent: `Tailored resume v${latest.version_number} is generating...` }));
      return;
    }

    if (latest.status === "failed") {
      container.appendChild(
        el("div", {
          className: "banner banner--error",
          textContent: `Tailored resume v${latest.version_number} failed: ${latest.error_message || "Generation did not complete."}`,
        })
      );
      container.appendChild(
        el("div", { className: "entry-actions", style: "margin-top: 0.75rem;" }, [
          el("button", {
            type: "button",
            className: "btn btn-secondary btn-sm",
            textContent: "Generate Rule-Based Proposal",
            onClick: async () => {
              clearBanner(banner);
              try {
                const payload = { refresh: true, use_ai: false };
                if (selectedResumeSelect.value) payload.source_resume_id = selectedResumeSelect.value;
                await apiFetch(`/api/jobs/${jobId}/tailored-resume/`, {
                  method: "POST",
                  headers: { "Content-Type": "application/json" },
                  body: JSON.stringify(payload),
                });
                showBanner(banner, "Rule-based tailored proposal queued.", "info");
                await loadAll({ quiet: true });
              } catch (err) {
                showBanner(banner, err.message, "error");
              }
            },
          }),
        ])
      );
      return;
    }

    const headerBadges = el("div", { className: "badge-row" }, [
      el("span", { className: `badge ${statusBadgeClass(latest.status)}`, textContent: `v${latest.version_number}: ${labelize(latest.status)}` }),
      el("span", { className: "badge badge--informational", textContent: `Source: ${latest.source_resume_title || "Library Resume"}` }),
      latest.ai_used
        ? el("span", { className: "badge badge--preferred", textContent: `AI: ${latest.ai_provider} (${latest.prompt_version})` })
        : el("span", { className: "badge badge--unknown", textContent: "Deterministic ordering" }),
    ]);
    container.appendChild(headerBadges);

    if ((latest.evidence_warnings || []).length) {
      container.appendChild(el("div", { className: "banner banner--warning", style: "margin-top: 0.65rem;", textContent: latest.evidence_warnings.join(" | ") }));
    }

    const diffGrid = el("div", { className: "diff-grid" }, [
      el("div", { className: "detail-box" }, [
        el("h3", { textContent: "Proposed Changes Summary" }),
        (latest.changes_summary || []).length
          ? el("ul", { className: "plain-list" }, latest.changes_summary.map((c) => el("li", { textContent: c })))
          : el("p", { className: "muted", textContent: "Reordered verified sections." }),
        (latest.clarifications_needed || []).length
          ? el("div", { className: "banner banner--info", textContent: latest.clarifications_needed.join(" | ") })
          : null,
      ]),
      el("div", { className: "detail-box" }, [
        el("h3", { textContent: "Tailored Sections Preview & Edit" }),
        el("pre", { className: "tailored-preview", textContent: latest.proposed_plain_text || "" }),
      ]),
    ]);
    container.appendChild(diffGrid);

    const summaryInput = el("textarea", { rows: "2" });
    summaryInput.value = (latest.proposed_sections && latest.proposed_sections.summary) || "";
    const skillsInput = el("input", {
      type: "text",
      value: ((latest.proposed_sections && latest.proposed_sections.skills_ordered) || []).join(", "),
    });

    const editForm = el("div", { className: "stack-form", style: "margin-top: 0.75rem;" }, [
      el("label", {}, ["Edit tailored summary (clears existing approval on change)", summaryInput]),
      el("label", {}, ["Edit ordered verified skills (comma-separated)", skillsInput]),
    ]);
    container.appendChild(editForm);

    const btns = el("div", { className: "entry-actions", style: "margin-top: 0.75rem;" }, [
      el("button", {
        type: "button",
        className: "btn btn-secondary btn-sm",
        textContent: "Save Tailored Edits",
        onClick: async () => {
          clearBanner(banner);
          const nextSections = {
            ...(latest.proposed_sections || {}),
            summary: summaryInput.value.trim(),
            skills_ordered: skillsInput.value.split(",").map((s) => s.trim()).filter(Boolean),
          };
          try {
            await apiFetch(`/api/tailored-resumes/${latest.id}/`, {
              method: "PATCH",
              headers: { "Content-Type": "application/json" },
              body: JSON.stringify({ proposed_sections: nextSections }),
            });
            showBanner(banner, "Tailored proposal updated. Re-approve before using it.", "info");
            await loadAll({ quiet: true });
          } catch (err) {
            showBanner(banner, err.message, "error");
          }
        },
      }),
      el("button", {
        type: "button",
        className: "btn btn-primary btn-sm",
        textContent: latest.approval_valid ? "Approved" : "Approve Tailored Version",
        disabled: latest.approval_valid ? "disabled" : null,
        onClick: async () => {
          clearBanner(banner);
          try {
            await apiFetch(`/api/tailored-resumes/${latest.id}/approve/`, { method: "POST" });
            showBanner(banner, `Tailored resume v${latest.version_number} approved.`, "success");
            await loadAll({ quiet: true });
          } catch (err) {
            showBanner(banner, err.message, "error");
          }
        },
      }),
      el("button", {
        type: "button",
        className: "btn btn-danger btn-sm",
        textContent: "Reject Proposal",
        onClick: async () => {
          clearBanner(banner);
          try {
            await apiFetch(`/api/tailored-resumes/${latest.id}/reject/`, {
              method: "POST",
              headers: { "Content-Type": "application/json" },
              body: JSON.stringify({ reason: "Prefer original library resume" }),
            });
            showBanner(banner, "Tailored proposal rejected; original library resume stays selected.", "info");
            await loadAll({ quiet: true });
          } catch (err) {
            showBanner(banner, err.message, "error");
          }
        },
      }),
      latest.approval_valid && state.prep
        ? el("button", {
            type: "button",
            className: "btn btn-secondary btn-sm",
            textContent: state.prep.use_tailored_resume ? "Use Original Selected Resume" : "Use Approved Tailored Version",
            onClick: async () => {
              clearBanner(banner);
              try {
                await apiFetch(`/api/application-preparations/${state.prep.id}/`, {
                  method: "PATCH",
                  headers: { "Content-Type": "application/json" },
                  body: JSON.stringify({ use_tailored_resume: !state.prep.use_tailored_resume }),
                });
                showBanner(banner, !state.prep.use_tailored_resume ? "Using approved tailored resume." : "Switched back to original library resume.", "info");
                await loadAll({ quiet: true });
              } catch (err) {
                showBanner(banner, err.message, "error");
              }
            },
          })
        : null,
      latest.approval_valid
        ? el("a", {
            href: `/api/tailored-resumes/${latest.id}/download/?export=docx`,
            className: "btn btn-primary btn-sm",
            textContent: "Download DOCX",
          })
        : null,
      latest.approval_valid
        ? el("a", {
            href: `/api/tailored-resumes/${latest.id}/download/?export=pdf`,
            className: "btn btn-secondary btn-sm",
            textContent: "Download PDF",
          })
        : null,
      latest.approval_valid
        ? el("a", {
            href: `/api/tailored-resumes/${latest.id}/download/?export=txt`,
            className: "btn btn-secondary btn-sm",
            textContent: "Text Preview (.txt)",
          })
        : null,
    ]);
    container.appendChild(btns);
  }

  function renderFields() {
    const container = document.getElementById("fields-container");
    container.textContent = "";

    const prep = state.prep;
    const mappings = prep ? prep.field_mappings || [] : [];
    if (!mappings.length) {
      saveFieldsBtn.disabled = true;
      container.appendChild(el("div", { className: "empty-state", textContent: "Prepare the application package to map verified fields." }));
      return;
    }
    saveFieldsBtn.disabled = false;

    const rows = mappings.map((m) => {
      const valueInput = el("input", {
        type: "text",
        value: m.display_value || "",
        placeholder: m.is_sensitive ? "Enter explicit declaration" : "Enter value or verify profile",
        "data-field-key": m.field_key,
        className: "field-map-input",
      });
      const approveBox = (m.is_sensitive || m.requires_user_approval)
        ? el("input", {
            type: "checkbox",
            "data-approve-key": m.field_key,
            className: "field-approve-check",
          })
        : null;
      if (approveBox && m.is_approved) approveBox.checked = true;

      const labelCell = el("div", {}, [
        el("strong", { textContent: m.field_label }),
        m.is_sensitive
          ? el("span", {
              className: `badge ${m.is_required ? "badge--mandatory" : "badge--informational"}`,
              style: "margin-left: 0.4rem;",
              textContent: m.is_required ? "Sensitive · Required by job" : "Sensitive · Optional",
            })
          : null,
        m.notes ? el("div", { className: "muted", textContent: m.notes }) : null,
      ]);

      const approveCell = approveBox
        ? el("label", { className: "checkbox-row" }, [approveBox, "Approve"])
        : el("span", { className: "muted", textContent: m.is_required ? "Required" : "Optional" });

      return el("tr", {}, [
        el("td", {}, [labelCell]),
        el("td", {}, [el("span", { className: `badge ${statusBadgeClass(m.verification_status)}`, textContent: labelize(m.verification_status) })]),
        el("td", { textContent: m.source_reference || labelize(m.source_type) }),
        el("td", {}, [valueInput]),
        el("td", {}, [approveCell]),
      ]);
    });

    const table = el("table", { className: "data-table" }, [
      el("thead", {}, [
        el("tr", {}, [
          el("th", { textContent: "Field" }),
          el("th", { textContent: "Verification" }),
          el("th", { textContent: "Source" }),
          el("th", { textContent: "Mapped Value" }),
          el("th", { textContent: "Approval" }),
        ]),
      ]),
      el("tbody", {}, rows),
    ]);
    container.appendChild(el("div", { className: "table-wrap" }, [table]));
  }

  function renderAnswers() {
    const container = document.getElementById("answers-container");
    container.textContent = "";

    const prep = state.prep;
    const answers = prep ? prep.answers || [] : [];
    if (!answers.length) {
      container.appendChild(el("div", { className: "empty-state", textContent: "Prepare the application package to draft screening answers." }));
      return;
    }

    answers.forEach((ans) => {
      const textarea = el("textarea", {
        rows: "3",
        placeholder: ans.is_sensitive ? "Sensitive question: enter your truthful response manually" : "Review or edit drafted answer...",
      });
      textarea.value = ans.edited_answer || ans.draft_answer || "";

      const badges = el("div", { className: "badge-row" }, [
        el("span", { className: `badge ${statusBadgeClass(ans.status)}`, textContent: labelize(ans.status) }),
        el("span", { className: "badge badge--informational", textContent: labelize(ans.question_category) }),
        ans.is_sensitive ? el("span", { className: "badge badge--mandatory", textContent: "Sensitive — manual entry" }) : null,
        ans.is_approved ? el("span", { className: "badge badge--completed", textContent: "Approved" }) : null,
      ]);

      const cardChildren = [
        el("div", { className: "entry-card-top" }, [
          el("div", {}, [
            el("div", { className: "entry-title", textContent: ans.question_text }),
            (ans.source_fields || []).length
              ? el("div", { className: "muted", textContent: `Sources: ${ans.source_fields.join(", ")}` })
              : null,
          ]),
          badges,
        ]),
      ];

      if (ans.clarification_prompt) {
        cardChildren.push(el("div", { className: "banner banner--warning", textContent: ans.clarification_prompt }));
      }
      if ((ans.supporting_evidence || []).length) {
        const evSummary = ans.supporting_evidence.map((e) => `${e.source_field}: ${e.excerpt}`).join(" | ");
        cardChildren.push(el("div", { className: "evidence-quote", textContent: `Evidence: ${evSummary}` }));
      }
      cardChildren.push(textarea);
      cardChildren.push(
        el("div", { className: "entry-actions" }, [
          el("button", {
            type: "button",
            className: "btn btn-secondary btn-sm",
            textContent: "Save Draft Edit",
            onClick: async () => {
              clearBanner(banner);
              try {
                await apiFetch(`/api/application-preparations/${prep.id}/`, {
                  method: "PATCH",
                  headers: { "Content-Type": "application/json" },
                  body: JSON.stringify({
                    answer_updates: [{ id: ans.id, edited_answer: textarea.value.trim(), is_approved: false }],
                  }),
                });
                showBanner(banner, "Answer saved. Approve when ready.", "info");
                await loadAll({ quiet: true });
              } catch (err) {
                showBanner(banner, err.message, "error");
              }
            },
          }),
          el("button", {
            type: "button",
            className: "btn btn-primary btn-sm",
            textContent: ans.is_approved ? "Approved" : "Approve Answer",
            disabled: ans.is_approved ? "disabled" : null,
            onClick: async () => {
              clearBanner(banner);
              try {
                await apiFetch(`/api/application-preparations/${prep.id}/`, {
                  method: "PATCH",
                  headers: { "Content-Type": "application/json" },
                  body: JSON.stringify({
                    answer_updates: [{ id: ans.id, edited_answer: textarea.value.trim(), is_approved: true }],
                  }),
                });
                showBanner(banner, "Application answer approved.", "success");
                await loadAll({ quiet: true });
              } catch (err) {
                showBanner(banner, err.message, "error");
              }
            },
          }),
          el("button", {
            type: "button",
            className: "btn btn-secondary btn-sm",
            textContent: "Regenerate",
            onClick: async () => {
              clearBanner(banner);
              try {
                await apiFetch(`/api/application-preparations/${prep.id}/answers/${ans.id}/regenerate/`, {
                  method: "POST",
                  headers: { "Content-Type": "application/json" },
                  body: JSON.stringify({ use_ai: true }),
                });
                showBanner(banner, "Answer regeneration queued.", "info");
                setTimeout(() => loadAll({ quiet: true }), 1000);
                setTimeout(() => loadAll({ quiet: true }), 2500);
              } catch (err) {
                showBanner(banner, err.message, "error");
              }
            },
          }),
        ])
      );

      container.appendChild(el("article", { className: "entry-card" }, cardChildren));
    });
  }

  function renderExecutionSection() {
    const badgeWrap = document.getElementById("execution-status-badge");
    const container = document.getElementById("execution-container");
    if (!badgeWrap || !container) return;
    badgeWrap.textContent = "";
    container.textContent = "";

    const prep = state.prep;
    const ex = state.execution;
    if (!prep || !ex) {
      container.appendChild(
        el("div", {
          className: "empty-state",
          textContent: "Prepare the application package first to inspect destination support and authorization controls.",
        })
      );
      return;
    }

    const displayStatus = ex.status || "awaiting_authorization";
    badgeWrap.appendChild(el("span", { className: `badge ${statusBadgeClass(displayStatus)}`, textContent: labelize(displayStatus) }));
    badgeWrap.appendChild(el("span", { className: `badge ${statusBadgeClass(ex.destination_support)}`, textContent: `${labelize(ex.destination_connector)} · ${labelize(ex.destination_support)}` }));

    const isReady = prep.effective_status === "ready";
    const metaGrid = el("div", { className: "meta-kv" }, [
      el("div", { className: "meta-kv-item" }, [
        el("span", { className: "meta-kv-label", textContent: "Destination & Support" }),
        el("span", { className: "meta-kv-value", textContent: `${labelize(ex.destination_connector)} (${labelize(ex.destination_support)})` }),
      ]),
      el("div", { className: "meta-kv-item" }, [
        el("span", { className: "meta-kv-label", textContent: "Reviewed Content Hash" }),
        el("span", { className: "meta-kv-value", textContent: ex.current_payload_hash ? ex.current_payload_hash.slice(0, 16) + "..." : "N/A" }),
      ]),
      el("div", { className: "meta-kv-item" }, [
        el("span", { className: "meta-kv-label", textContent: "Authorization State" }),
        el("span", {
          className: `badge ${ex.authorization_valid ? "badge--completed" : "badge--unknown"}`,
          textContent: ex.authorization_valid
            ? "Valid exact-hash authorization"
            : ex.is_authorized
              ? "Invalidated — content changed"
              : "Not yet authorized",
        }),
      ]),
      el("div", { className: "meta-kv-item" }, [
        el("span", { className: "meta-kv-label", textContent: "Target URL" }),
        safeExternalUrl(ex.target_url)
          ? el("a", {
              className: "meta-kv-value",
              href: safeExternalUrl(ex.target_url),
              target: "_blank",
              rel: "noopener noreferrer",
              textContent: ex.target_url,
            })
          : el("span", { className: "meta-kv-value", textContent: ex.target_url ? "Invalid or non-HTTPS URL" : "Missing destination URL" }),
      ]),
    ]);
    container.appendChild(metaGrid);

    if (ex.destination_reason) {
      container.appendChild(
        el("div", {
          className: `banner ${ex.destination_support === "unsupported" ? "banner--warning" : "banner--info"}`,
          style: "margin-top: 0.75rem;",
          textContent: ex.destination_reason,
        })
      );
    }

    if (ex.status === "uncertain" || ex.retry_blocked) {
      const msg = (ex.intervention_details && ex.intervention_details.message) || ex.failure_message || "Submission outcome is uncertain. Inspect destination before retrying.";
      container.appendChild(
        el("div", { className: "banner banner--warning", style: "margin-top: 0.75rem;" }, [
          el("strong", { textContent: "Uncertain submission — blind retries blocked: " }),
          document.createTextNode(msg),
        ])
      );
    } else if (ex.status === "pending_approval" && (ex.intervention_reason || ex.failure_message)) {
      const iMsg = (ex.intervention_details && ex.intervention_details.message) || ex.failure_message;
      const missingList = (ex.intervention_details && ex.intervention_details.missing_fields) || [];
      const extra = missingList.length ? ` Missing fields: ${missingList.join(", ")}.` : "";
      container.appendChild(
        el("div", { className: "banner banner--warning", style: "margin-top: 0.75rem;" }, [
          el("strong", { textContent: `Intervention required (${labelize(ex.intervention_reason)}): ` }),
          document.createTextNode(`${iMsg}${extra}`),
        ])
      );
    } else if (ex.status === "failed" && ex.failure_message) {
      container.appendChild(
        el("div", { className: "banner banner--error", style: "margin-top: 0.75rem;", textContent: ex.failure_message })
      );
    } else if (ex.status === "confirmed") {
      const refSuffix = ex.confirmation_reference ? ` Reference: ${ex.confirmation_reference}.` : "";
      container.appendChild(
        el("div", {
          className: "banner banner--success",
          style: "margin-top: 0.75rem;",
          textContent: `Submission verified by destination signals.${refSuffix}`,
        })
      );
    } else if (ex.status === "skipped") {
      container.appendChild(
        el("div", {
          className: "banner banner--info",
          style: "margin-top: 0.75rem;",
          textContent: ex.failure_message || "Application skipped in the current session.",
        })
      );
    }

    const busy = ["queued", "executing"].includes(ex.status);
    if (busy) {
      container.appendChild(
        el("div", {
          className: "banner banner--info",
          style: "margin-top: 0.75rem;",
          textContent: "Executing authorized submission in background browser worker...",
        })
      );
    }

    let sensAckBox = null;
    if (ex.requires_sensitive_ack && !["confirmed", "uncertain", "queued", "executing"].includes(ex.status)) {
      sensAckBox = el("input", { type: "checkbox", id: "exec-sensitive-ack-checkbox" });
      if (ex.sensitive_acknowledged && ex.authorization_valid) sensAckBox.checked = true;
      container.appendChild(
        el("label", { className: "checkbox-row", style: "margin-top: 0.75rem;" }, [
          sensAckBox,
          "I explicitly confirm the reviewed sensitive/legal declarations and authorize submission of this exact package.",
        ])
      );
    }

    const actionRow = el("div", { className: "action-row", style: "margin-top: 0.85rem;" });

    if (!["confirmed", "uncertain", "queued", "executing"].includes(ex.status)) {
      actionRow.appendChild(
        el("button", {
          type: "button",
          id: "exec-authorize-btn",
          className: "btn btn-secondary btn-sm",
          disabled: !isReady ? "disabled" : null,
          textContent: ex.authorization_valid ? "Re-Authorize Exact Package" : "Authorize Exact Package",
          onClick: async () => {
            clearBanner(banner);
            try {
              const res = await apiFetch(`/api/application-preparations/${prep.id}/execution/authorize/`, {
                method: "POST",
                headers: { "Content-Type": "application/json" },
                body: JSON.stringify({
                  expected_content_hash: ex.current_payload_hash,
                  sensitive_acknowledged: sensAckBox ? sensAckBox.checked : false,
                }),
              });
              state.execution = res;
              showBanner(banner, "Exact application content authorized.", "success");
              renderExecutionSection();
              syncPolling();
            } catch (err) {
              showBanner(banner, err.message, "error");
            }
          },
        })
      );

      actionRow.appendChild(
        el("button", {
          type: "button",
          id: "exec-start-btn",
          className: "btn btn-primary btn-sm",
          disabled: !(isReady && ex.authorization_valid) ? "disabled" : null,
          textContent: "Start Submission",
          onClick: async () => {
            clearBanner(banner);
            try {
              const res = await apiFetch(`/api/application-preparations/${prep.id}/execution/start/`, {
                method: "POST",
                headers: { "Content-Type": "application/json" },
                body: JSON.stringify({ expected_content_hash: ex.current_payload_hash }),
              });
              state.execution = res;
              showBanner(banner, "Authorized submission queued in browser worker.", "info");
              renderExecutionSection();
              syncPolling();
              await waitForSettled();
            } catch (err) {
              showBanner(banner, err.message, "error");
              await loadAll({ quiet: true });
            }
          },
        })
      );

      actionRow.appendChild(
        el("button", {
          type: "button",
          id: "exec-skip-btn",
          className: "btn btn-secondary btn-sm",
          textContent: "Skip Application",
          onClick: async () => {
            clearBanner(banner);
            try {
              const res = await apiFetch(`/api/application-preparations/${prep.id}/execution/skip/`, {
                method: "POST",
                headers: { "Content-Type": "application/json" },
                body: JSON.stringify({ reason: "Skipped from application preparation review." }),
              });
              state.execution = res;
              showBanner(banner, "Application marked as skipped for this session.", "info");
              renderExecutionSection();
            } catch (err) {
              showBanner(banner, err.message, "error");
            }
          },
        })
      );
    }

    if (ex.status === "uncertain") {
      actionRow.appendChild(
        el("button", {
          type: "button",
          id: "exec-check-uncertain-btn",
          className: "btn btn-secondary btn-sm",
          textContent: "Inspect Destination (Read-Only)",
          onClick: async () => {
            clearBanner(banner);
            try {
              const res = await apiFetch(`/api/application-preparations/${prep.id}/execution/resolve-uncertain/`, {
                method: "POST",
                headers: { "Content-Type": "application/json" },
                body: JSON.stringify({ action: "check_destination" }),
              });
              state.execution = res;
              showBanner(banner, "Read-only destination check finished.", "info");
              renderExecutionSection();
            } catch (err) {
              showBanner(banner, err.message, "error");
            }
          },
        })
      );
      actionRow.appendChild(
        el("button", {
          type: "button",
          id: "exec-confirm-uncertain-btn",
          className: "btn btn-primary btn-sm",
          textContent: "Confirm Submitted Externally",
          onClick: async () => {
            clearBanner(banner);
            try {
              const res = await apiFetch(`/api/application-preparations/${prep.id}/execution/resolve-uncertain/`, {
                method: "POST",
                headers: { "Content-Type": "application/json" },
                body: JSON.stringify({ action: "confirm_submitted", notes: "Verified manually via portal/inbox." }),
              });
              state.execution = res;
              showBanner(banner, "Submission outcome confirmed.", "success");
              renderExecutionSection();
            } catch (err) {
              showBanner(banner, err.message, "error");
            }
          },
        })
      );
      actionRow.appendChild(
        el("button", {
          type: "button",
          id: "exec-unlock-retry-btn",
          className: "btn btn-secondary btn-sm",
          textContent: "No Application Sent — Allow Fresh Retry",
          onClick: async () => {
            clearBanner(banner);
            try {
              const res = await apiFetch(`/api/application-preparations/${prep.id}/execution/resolve-uncertain/`, {
                method: "POST",
                headers: { "Content-Type": "application/json" },
                body: JSON.stringify({ action: "allow_retry", notes: "Verified no prior submission exists." }),
              });
              state.execution = res;
              showBanner(banner, "Uncertain lock cleared; fresh authorization required before retry.", "info");
              renderExecutionSection();
            } catch (err) {
              showBanner(banner, err.message, "error");
            }
          },
        })
      );
    }

    if (ex.exists && !["queued", "executing", "uncertain", "confirmed"].includes(ex.status)) {
      actionRow.appendChild(
        el("button", {
          type: "button",
          id: "exec-clear-btn",
          className: "btn btn-secondary btn-sm",
          textContent: "Clear Temporary Result",
          onClick: async () => {
            clearBanner(banner);
            try {
              const res = await apiFetch(`/api/application-preparations/${prep.id}/execution/`, {
                method: "DELETE",
              });
              state.execution = res;
              showBanner(banner, "Temporary execution result cleared.", "info");
              renderExecutionSection();
            } catch (err) {
              showBanner(banner, err.message, "error");
            }
          },
        })
      );
    }

    container.appendChild(actionRow);

    if (ex.submission_evidence && Object.keys(ex.submission_evidence).length) {
      const ev = ex.submission_evidence;
      const evBox = el("div", { className: "detail-box", style: "margin-top: 0.9rem;" }, [
        el("h3", { textContent: "Temporary Submission Evidence" }),
        el("div", { className: "muted", textContent: `Verification signals: ${(ev.matched_signals || []).join(", ") || "None recorded"}` }),
        ev.redacted_snippet ? el("div", { className: "muted", textContent: `Page excerpt: ${ev.redacted_snippet}` }) : null,
        el("div", {
          className: "muted",
          textContent: ex.expires_at
            ? `Temporary session result — auto-expires ${new Date(ex.expires_at).toLocaleString()} (no permanent application history kept).`
            : "Temporary session state only; no application history or hiring progress is stored.",
        }),
      ]);
      container.appendChild(evBox);
    }
  }

  function renderAll() {
    renderTopStats();
    renderReadiness();
    renderRecommendation();
    renderPortalComparison();
    renderTailoredSection();
    renderFields();
    renderAnswers();
    renderExecutionSection();
    syncPolling();
  }

  async function optionalFetch(url) {
    try {
      return await apiFetch(url);
    } catch (err) {
      if (err.status === 404) return null;
      throw err;
    }
  }

  async function loadAll({ quiet = false } = {}) {
    try {
      const [prep, rec, tailoredPayload, job] = await Promise.all([
        optionalFetch(`/api/jobs/${jobId}/application-preparation/`),
        optionalFetch(`/api/jobs/${jobId}/resume-recommendation/`),
        optionalFetch(`/api/jobs/${jobId}/tailored-resume/`),
        apiFetch(`/api/jobs/discovered/${jobId}/`),
      ]);
      state.prep = prep;
      state.execution = prep && prep.execution_preview ? prep.execution_preview : null;
      if (!prep && job) {
        document.getElementById("prep-job-title").textContent = `${job.title} — Preparation`;
        document.getElementById("prep-job-subtitle").textContent = `${job.company_name || "Company unknown"} · ${job.location || "Location unspecified"}`;
      }
      state.rec = rec;
      state.tailoredVersions = tailoredPayload && tailoredPayload.results ? tailoredPayload.results : [];
      renderAll();
    } catch (err) {
      if (!quiet) showBanner(banner, err.message, "error");
    }
  }

  runPrepBtn.addEventListener("click", async () => {
    clearBanner(banner);
    runPrepBtn.disabled = true;
    try {
      await apiFetch(`/api/jobs/${jobId}/prepare-application/`, {
        method: "POST",
        headers: { "Content-Type": "application/json" },
        body: JSON.stringify({ refresh: Boolean(state.prep) }),
      });
      showBanner(banner, "Application preparation queued.", "info");
      await loadAll({ quiet: true });
    } catch (err) {
      showBanner(banner, err.message, "error");
    } finally {
      runPrepBtn.disabled = false;
    }
  });

  runRecBtn.addEventListener("click", async () => {
    clearBanner(banner);
    try {
      await apiFetch(`/api/jobs/${jobId}/resume-recommendation/`, {
        method: "POST",
        headers: { "Content-Type": "application/json" },
        body: JSON.stringify({ refresh: Boolean(state.rec) }),
      });
      showBanner(banner, "Resume recommendation queued.", "info");
      await loadAll({ quiet: true });
    } catch (err) {
      showBanner(banner, err.message, "error");
    }
  });

  saveResumeBtn.addEventListener("click", async () => {
    if (!state.prep || !selectedResumeSelect.value) return;
    clearBanner(banner);
    try {
      await apiFetch(`/api/application-preparations/${state.prep.id}/`, {
        method: "PATCH",
        headers: { "Content-Type": "application/json" },
        body: JSON.stringify({ selected_resume_id: selectedResumeSelect.value }),
      });
      showBanner(banner, "Selected resume updated on application preparation.", "success");
      await loadAll({ quiet: true });
    } catch (err) {
      showBanner(banner, err.message, "error");
    }
  });

  generateTailoredBtn.addEventListener("click", async () => {
    clearBanner(banner);
    generateTailoredBtn.disabled = true;
    try {
      const payload = { refresh: state.tailoredVersions.length > 0 };
      if (selectedResumeSelect.value) payload.source_resume_id = selectedResumeSelect.value;
      await apiFetch(`/api/jobs/${jobId}/tailored-resume/`, {
        method: "POST",
        headers: { "Content-Type": "application/json" },
        body: JSON.stringify(payload),
      });
      showBanner(banner, "Tailored resume proposal queued.", "info");
      await loadAll({ quiet: true });
    } catch (err) {
      showBanner(banner, err.message, "error");
    } finally {
      generateTailoredBtn.disabled = false;
    }
  });

  saveFieldsBtn.addEventListener("click", async () => {
    if (!state.prep) return;
    clearBanner(banner);
    const updates = [];
    document.querySelectorAll(".field-map-input").forEach((input) => {
      const key = input.getAttribute("data-field-key");
      const approveEl = document.querySelector(`.field-approve-check[data-approve-key="${key}"]`);
      const entry = { field_key: key, display_value: input.value.trim() };
      if (approveEl) entry.is_approved = approveEl.checked;
      updates.push(entry);
    });
    try {
      await apiFetch(`/api/application-preparations/${state.prep.id}/`, {
        method: "PATCH",
        headers: { "Content-Type": "application/json" },
        body: JSON.stringify({ field_updates: updates }),
      });
      showBanner(banner, "Field mappings and approvals updated.", "success");
      await loadAll({ quiet: true });
    } catch (err) {
      showBanner(banner, err.message, "error");
    }
  });

  addQuestionForm.addEventListener("submit", async (e) => {
    e.preventDefault();
    if (!state.prep) {
      showBanner(banner, "Prepare the application package before adding custom questions.", "error");
      return;
    }
    clearBanner(banner);
    const qText = addQuestionForm.elements.question_text.value.trim();
    if (!qText) return;
    try {
      await apiFetch(`/api/application-preparations/${state.prep.id}/`, {
        method: "PATCH",
        headers: { "Content-Type": "application/json" },
        body: JSON.stringify({ new_question: { question_text: qText } }),
      });
      addQuestionForm.reset();
      showBanner(banner, "Screening question added and drafted.", "success");
      await loadAll({ quiet: true });
    } catch (err) {
      showBanner(banner, err.message, "error");
    }
  });

  initSession()
    .then(async (user) => {
      if (!user) {
        authGate.classList.remove("hidden");
        workspace.classList.add("hidden");
        return;
      }
      authGate.classList.add("hidden");
      workspace.classList.remove("hidden");
      await loadAll();
    })
    .catch((err) => {
      authGate.classList.remove("hidden");
      showBanner(banner, err.message, "error");
    });
})();
