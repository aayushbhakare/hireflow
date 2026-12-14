"use strict";

(function () {
  const { apiFetch, showBanner, clearBanner, el, openCustomModal, initSession } = window.HireFlow;

  const state = {
    connectors: [],
    schedule: null,
    page: 1,
    pollTimer: null,
    evalPollTimer: null,
  };

  const banner = document.getElementById("status-banner");
  const authGate = document.getElementById("auth-gate");
  const workspace = document.getElementById("discover-workspace");
  const reconAlert = document.getElementById("reconnection-alert-banner");
  const discoverNowBtn = document.getElementById("discover-now-btn");
  const refreshBtn = document.getElementById("refresh-dashboard-btn");
  const sourceGroupEl = document.getElementById("source-selector-group");
  const scheduleForm = document.getElementById("schedule-form");
  const pauseBtn = document.getElementById("pause-schedule-btn");
  const resumeBtn = document.getElementById("resume-schedule-btn");
  const filterForm = document.getElementById("jobs-filter-form");
  const jobsLoading = document.getElementById("jobs-loading");
  const jobsEmpty = document.getElementById("jobs-empty");
  const jobsListEl = document.getElementById("jobs-list");
  const paginationEl = document.getElementById("jobs-pagination");
  const prevBtn = document.getElementById("jobs-prev-btn");
  const nextBtn = document.getElementById("jobs-next-btn");
  const pageLabel = document.getElementById("jobs-page-label");

  function safeHttpsUrl(url) {
    return typeof url === "string" && url.startsWith("https://") ? url : null;
  }

  function formatDate(iso) {
    return iso ? new Date(iso).toLocaleString() : "Unknown";
  }

  function connBadgeClass(connState) {
    if (connState === "connected") return "badge--healthy";
    if (connState === "session_expired" || connState === "authentication_required") return "badge--needs_reconnection";
    if (connState === "error") return "badge--error";
    return "badge--unknown";
  }

  function runBadgeClass(val) {
    if (val === "completed") return "badge--completed";
    if (val === "partial" || val === "running" || val === "pending") return "badge--processing";
    if (val === "session_expired") return "badge--needs_reconnection";
    if (val === "failed") return "badge--failed";
    return "badge--unknown";
  }

  function stopPolling() {
    if (state.pollTimer !== null) {
      clearInterval(state.pollTimer);
      state.pollTimer = null;
    }
  }

  function stopEvalPolling() {
    if (state.evalPollTimer !== null) {
      clearInterval(state.evalPollTimer);
      state.evalPollTimer = null;
    }
  }

  function updateEvaluationPolling(jobs) {
    const active = jobs.some((j) => j.evaluation_summary && ["pending", "processing"].includes(j.evaluation_summary.effective_status));
    if (active && state.evalPollTimer === null) {
      state.evalPollTimer = setInterval(() => loadJobs({ quiet: true }), 2500);
    } else if (!active) {
      stopEvalPolling();
    }
  }

  function eligibilityBadgeClass(val) {
    if (val === "eligible") return "badge--completed";
    if (val === "ineligible") return "badge--failed";
    return "badge--unknown";
  }

  function priorityBadgeClass(val) {
    if (val === "high") return "badge--completed";
    if (val === "medium") return "badge--preferred";
    if (val === "low") return "badge--informational";
    return "badge--unknown";
  }

  function factorStatusBadgeClass(val) {
    if (val === "matched" || val === "met") return "badge--completed";
    if (val === "partial") return "badge--processing";
    if (val === "unmatched" || val === "not_met") return "badge--failed";
    return "badge--unknown";
  }

  async function triggerEvaluation(jobId, { refresh = false, retry = false } = {}) {
    clearBanner(banner);
    try {
      const endpoint = retry ? `/api/jobs/${jobId}/evaluation/retry/` : `/api/jobs/${jobId}/evaluate/`;
      const options = retry
        ? { method: "POST" }
        : {
            method: "POST",
            headers: { "Content-Type": "application/json" },
            body: JSON.stringify({ refresh }),
          };
      const res = await apiFetch(endpoint, options);
      showBanner(
        banner,
        res.reused ? "Reused existing up-to-date job evaluation." : "Job evaluation queued.",
        res.reused ? "success" : "info"
      );
      await loadJobs({ quiet: true });
      return res;
    } catch (err) {
      showBanner(banner, err.message, "error");
      return null;
    }
  }

  async function openEvaluationModal(jobId, jobTitleHint = "") {
    clearBanner(banner);
    try {
      const detail = await apiFetch(`/api/jobs/${jobId}/evaluation/`);
      const dialog = document.querySelector("#hf-modal .hf-modal-dialog");
      if (dialog) dialog.classList.add("is-wide");

      openCustomModal({
        title: `Evaluation — ${detail.job_title || jobTitleHint}${detail.company_name ? ` (${detail.company_name})` : ""}`,
        renderBody: (body, close) => {
          if (detail.effective_status === "failed") {
            body.appendChild(
              el("div", {
                className: "banner banner--error",
                style: "margin-bottom: 0.85rem;",
                textContent: detail.error_message || "Evaluation failed.",
              })
            );
          } else if (detail.is_stale) {
            const staleBox = el("div", { className: "banner banner--warning", style: "margin-bottom: 0.85rem; display: flex; justify-content: space-between; align-items: center; gap: 0.75rem; flex-wrap: wrap;" }, [
              el("span", { textContent: `Evaluation is stale (${(detail.stale_reasons || []).join(", ") || "inputs changed"}).` }),
              el("button", {
                type: "button",
                className: "btn btn-primary btn-sm",
                textContent: "Re-evaluate Now",
                onClick: async () => {
                  close();
                  await triggerEvaluation(jobId, { refresh: true });
                },
              }),
            ]);
            body.appendChild(staleBox);
          }

          const scoreLabel =
            detail.suitability_score !== null && detail.suitability_score !== undefined
              ? `${Number(detail.suitability_score).toFixed(1)}% (${detail.is_provisional ? "Provisional" : "Complete"})`
              : "Unknown";
          body.appendChild(
            el("div", { className: "meta-kv", style: "margin-bottom: 0.9rem;" }, [
              el("div", { className: "meta-kv-item" }, [
                el("span", { className: "meta-kv-label", textContent: "Eligibility" }),
                el("div", { style: "margin-top: 0.2rem;" }, [
                  el("span", { className: `badge ${eligibilityBadgeClass(detail.eligibility_status)}`, textContent: detail.eligibility_status }),
                ]),
              ]),
              el("div", { className: "meta-kv-item" }, [
                el("span", { className: "meta-kv-label", textContent: "Suitability Score" }),
                el("span", { className: "meta-kv-value", textContent: scoreLabel }),
              ]),
              el("div", { className: "meta-kv-item" }, [
                el("span", { className: "meta-kv-label", textContent: "Completeness" }),
                el("span", {
                  className: "meta-kv-value",
                  textContent: `${detail.evaluated_weight}/100 weight (${Number(detail.completeness_pct || 0).toFixed(0)}%) · ${detail.unknown_weight} unknown`,
                }),
              ]),
              el("div", { className: "meta-kv-item" }, [
                el("span", { className: "meta-kv-label", textContent: "Application Priority" }),
                el("div", { style: "margin-top: 0.2rem;" }, [
                  el("span", {
                    className: `badge ${priorityBadgeClass(detail.priority_category)}`,
                    textContent: `${detail.priority_category.replace(/_/g, " ")}${detail.priority_score !== null ? ` (${Number(detail.priority_score).toFixed(0)})` : ""}`,
                  }),
                ]),
              ]),
            ])
          );

          if (detail.eligibility_summary) {
            body.appendChild(el("p", { className: "muted", textContent: detail.eligibility_summary }));
          }

          if (detail.priority_reasoning && detail.priority_reasoning.explanation) {
            const pSec = el("div", { className: "eval-section" }, [
              el("h3", { textContent: "Priority Reasoning (Location Excluded)" }),
              el("p", { className: "muted", textContent: detail.priority_reasoning.explanation }),
            ]);
            const comps = detail.priority_reasoning.components || {};
            const compEntries = Object.entries(comps);
            if (compEntries.length) {
              pSec.appendChild(
                el(
                  "div",
                  { className: "chip-list", style: "margin-top: 0.4rem;" },
                  compEntries.map(([k, v]) => el("span", { className: "chip", textContent: `${k.replace(/_/g, " ")}: ${v}` }))
                )
              );
            }
            body.appendChild(pSec);
          }

          const checks = detail.eligibility_checks || [];
          if (checks.length) {
            const cSec = el("div", { className: "eval-section" }, [el("h3", { textContent: "Eligibility Checks" })]);
            const tbl = el("table", { className: "data-table" }, [
              el("thead", {}, [
                el("tr", {}, [
                  el("th", { textContent: "Requirement" }),
                  el("th", { textContent: "Class" }),
                  el("th", { textContent: "Assessment" }),
                  el("th", { textContent: "Explanation & Evidence" }),
                ]),
              ]),
              el(
                "tbody",
                {},
                checks.map((chk) =>
                  el("tr", {}, [
                    el("td", { textContent: chk.requirement }),
                    el("td", { textContent: chk.classification }),
                    el("td", {}, [
                      el("span", { className: `badge ${factorStatusBadgeClass(chk.assessment)}`, textContent: chk.assessment.replace(/_/g, " ") }),
                    ]),
                    el("td", {}, [
                      el("div", { textContent: chk.explanation }),
                      chk.candidate_evidence && chk.candidate_evidence.length
                        ? el("span", { className: "evidence-quote", textContent: `Candidate: ${chk.candidate_evidence.join(", ")}` })
                        : null,
                      chk.job_evidence && chk.job_evidence.length
                        ? el("span", { className: "evidence-quote", textContent: `Job: ${chk.job_evidence.join(" | ")}` })
                        : null,
                    ]),
                  ])
                )
              ),
            ]);
            cSec.appendChild(el("div", { className: "table-wrap" }, [tbl]));
            body.appendChild(cSec);
          }

          const factors = Object.values(detail.factor_assessments || {});
          if (factors.length) {
            const fSec = el("div", { className: "eval-section" }, [el("h3", { textContent: "Weighted Suitability Breakdown (11 Factors)" })]);
            const tbl = el("table", { className: "data-table" }, [
              el("thead", {}, [
                el("tr", {}, [
                  el("th", { textContent: "Factor" }),
                  el("th", { textContent: "Status" }),
                  el("th", { textContent: "Points" }),
                  el("th", { textContent: "Explanation & Evidence" }),
                ]),
              ]),
              el(
                "tbody",
                {},
                factors.map((f) =>
                  el("tr", {}, [
                    el("td", { textContent: `${f.label} (${f.max_weight})` }),
                    el("td", {}, [el("span", { className: `badge ${factorStatusBadgeClass(f.status)}`, textContent: f.status })]),
                    el("td", {
                      textContent: f.status === "unknown" || f.awarded_points === null ? `Unknown / ${f.max_weight}` : `${f.awarded_points} / ${f.max_weight}`,
                    }),
                    el("td", {}, [
                      el("div", { textContent: f.explanation }),
                      f.candidate_evidence && f.candidate_evidence.length
                        ? el("span", { className: "evidence-quote", textContent: `Candidate: ${f.candidate_evidence.join(", ")}` })
                        : null,
                      f.evidence_sources && f.evidence_sources.length
                        ? el("span", { className: "evidence-quote", textContent: `Sources: ${f.evidence_sources.join(", ")}` })
                        : null,
                    ]),
                  ])
                )
              ),
            ]);
            fSec.appendChild(el("div", { className: "table-wrap" }, [tbl]));
            body.appendChild(fSec);
          }

          [
            ["Key Strengths", detail.strengths || []],
            ["Gaps", detail.gaps || []],
            ["Missing Information", detail.missing_information || []],
            ["Clarifications Needed", detail.clarification_needed || []],
          ].forEach(([heading, items]) => {
            if (!items.length) return;
            const sec = el("div", { className: "eval-section" }, [
              el("h3", { textContent: heading }),
              el("ul", { className: "plain-list" }, items.map((line) => el("li", { textContent: line }))),
            ]);
            body.appendChild(sec);
          });
        },
        actions: [
          {
            label: detail.effective_status === "failed" ? "Retry Evaluation" : "Re-evaluate",
            className: "btn-primary btn-sm",
            value: "reeval",
          },
          { label: "Close", className: "btn-secondary btn-sm", value: null },
        ],
      }).then((actionVal) => {
        if (actionVal === "reeval") {
          triggerEvaluation(jobId, { refresh: true, retry: detail.effective_status === "failed" });
        }
      });
    } catch (err) {
      showBanner(banner, err.message, "error");
    }
  }

  function updatePolling(runs) {
    const active = runs.some((r) => ["pending", "running"].includes(r.status));
    if (active && state.pollTimer === null) {
      state.pollTimer = setInterval(() => loadAll({ quiet: true }), 2500);
    } else if (!active) {
      stopPolling();
    }
  }

  function renderSourceCheckboxes(connectors, enabledSources) {
    sourceGroupEl.textContent = "";
    const enabledSet = new Set(enabledSources || []);

    connectors.forEach((conn) => {
      const label = document.createElement("label");
      label.className = "pill-toggle";
      const input = document.createElement("input");
      input.type = "checkbox";
      input.name = "enabled_sources";
      input.value = conn.key;
      input.checked = enabledSet.has(conn.key);
      if (!conn.automated_discovery) {
        input.disabled = true;
        input.checked = false;
      }
      label.appendChild(input);
      const suffix = conn.support_level === "session_assisted" ? " (User-assisted)" : " (Unsupported)";
      label.appendChild(document.createTextNode(conn.automated_discovery ? conn.name : `${conn.name}${suffix}`));
      sourceGroupEl.appendChild(label);
    });
  }

  function renderConnectorCatalog(catalogPayload) {
    const connectors = catalogPayload.connectors || [];
    state.connectors = connectors;

    const automated = connectors.filter((c) => c.automated_discovery);
    document.getElementById("stat-sources-supported").textContent = `${automated.length} / ${connectors.length}`;
    document.getElementById("stat-sources-meta").textContent = `${automated.map((c) => c.name).join(", ")}`;
    document.getElementById("stat-total-jobs").textContent = String(catalogPayload.total_discovered_jobs || 0);

    const alerts = catalogPayload.reconnection_alerts || [];
    if (alerts.length) {
      reconAlert.textContent = "";
      reconAlert.appendChild(
        el("span", {
          textContent: `Portal reconnection required for: ${alerts.map((a) => a.name).join(", ")}. Other sources continue normally. `,
        })
      );
      reconAlert.appendChild(el("a", { href: "/portals/", textContent: "Open Portal Connections" }));
      reconAlert.classList.remove("hidden");
    } else {
      reconAlert.classList.add("hidden");
    }

    const grid = document.getElementById("connectors-grid");
    grid.textContent = "";
    connectors.forEach((conn) => {
      const levelText =
        conn.support_level === "fully_supported"
          ? "Supported"
          : conn.support_level === "session_assisted"
          ? "Session-assisted"
          : "Unsupported";
      const card = el("article", { className: "portal-card" }, [
        el("div", { className: "resume-card-top" }, [
          el("div", {}, [
            el("div", { className: "resume-title", textContent: conn.name }),
            el("div", { className: "muted", textContent: `${levelText} · ${conn.official_api ? "Official / Public API" : conn.requires_auth ? "User session required" : "Manual only"}` }),
          ]),
          el("span", { className: `badge ${connBadgeClass(conn.connection_state)}` }, [
            el("span", { className: "status-dot" }),
            conn.connection_state.replace(/_/g, " "),
          ]),
        ]),
        el("div", { className: "portal-meta" }, [
          el("div", { textContent: conn.connection_message }),
          conn.limitations ? el("div", { className: "muted", textContent: conn.limitations }) : null,
        ]),
      ]);
      grid.appendChild(card);
    });
  }

  function renderSchedule(schedule) {
    state.schedule = schedule;
    scheduleForm.elements.interval_minutes.value = String(schedule.interval_minutes || 360);
    scheduleForm.elements.run_ai_analysis.checked = Boolean(schedule.run_ai_analysis);
    const urls = (schedule.source_configs && schedule.source_configs.company_portal && schedule.source_configs.company_portal.urls) || [];
    scheduleForm.elements.company_urls.value = urls.join("\n");

    renderSourceCheckboxes(state.connectors, schedule.enabled_sources || []);

    const nextEl = document.getElementById("stat-next-run");
    const metaEl = document.getElementById("stat-schedule-meta");
    if (schedule.is_enabled) {
      nextEl.textContent = schedule.next_run_at ? new Date(schedule.next_run_at).toLocaleTimeString([], { hour: "2-digit", minute: "2-digit" }) : "Due";
      metaEl.textContent = schedule.next_run_at ? `Next: ${formatDate(schedule.next_run_at)}` : "Scheduled to run on next sweep";
    } else {
      nextEl.textContent = "Paused";
      metaEl.textContent = `Every ${Math.round((schedule.interval_minutes || 360) / 60)}h when resumed`;
    }

    pauseBtn.disabled = !schedule.is_enabled;
    resumeBtn.disabled = Boolean(schedule.is_enabled);
  }

  function renderLatestRun(runs) {
    const emptyEl = document.getElementById("latest-run-empty");
    const bodyEl = document.getElementById("latest-run-body");
    const badgeEl = document.getElementById("run-progress-badge");
    const lastRunEl = document.getElementById("stat-last-run");
    const lastStatusEl = document.getElementById("stat-last-status");

    if (!runs || !runs.length) {
      emptyEl.classList.remove("hidden");
      bodyEl.classList.add("hidden");
      badgeEl.className = "badge";
      badgeEl.textContent = "Idle";
      lastRunEl.textContent = "Never";
      lastStatusEl.textContent = "No completed runs yet";
      return;
    }

    const latest = runs[0];
    emptyEl.classList.add("hidden");
    bodyEl.classList.remove("hidden");
    badgeEl.className = `badge ${runBadgeClass(latest.status)}`;
    badgeEl.textContent = latest.status;
    discoverNowBtn.disabled = ["pending", "running"].includes(latest.status);

    lastRunEl.textContent = latest.completed_at ? new Date(latest.completed_at).toLocaleTimeString([], { hour: "2-digit", minute: "2-digit" }) : latest.status;
    lastStatusEl.textContent = `${latest.trigger_type} · ${formatDate(latest.created_at)}`;

    const sumEl = document.getElementById("latest-run-summary");
    sumEl.textContent = "";
    [
      ["Retrieved", latest.total_retrieved],
      ["New Jobs", latest.new_jobs_count],
      ["Updated", latest.updated_jobs_count],
      ["Duplicates", latest.duplicate_listings_count],
      ["Skipped (Filters)", latest.skipped_count],
      ["Missing Desc", latest.missing_description_count],
    ].forEach(([label, val]) => {
      sumEl.appendChild(
        el("div", { className: "meta-kv-item" }, [
          el("span", { className: "meta-kv-label", textContent: label }),
          el("span", { className: "meta-kv-value", textContent: String(val) }),
        ])
      );
    });

    const tbody = document.getElementById("run-sources-tbody");
    tbody.textContent = "";
    (latest.source_results || []).forEach((sr) => {
      tbody.appendChild(
        el("tr", {}, [
          el("td", { textContent: sr.source }),
          el("td", {}, [el("span", { className: `badge ${runBadgeClass(sr.status)}`, textContent: sr.status.replace(/_/g, " ") })]),
          el("td", { textContent: String(sr.retrieved_count) }),
          el("td", { textContent: String(sr.new_count) }),
          el("td", { textContent: String(sr.updated_count) }),
          el("td", { textContent: String(sr.duplicate_count) }),
          el("td", { textContent: String(sr.skipped_count) }),
          el("td", { textContent: String(sr.missing_description_count) }),
          el("td", { textContent: sr.error_message || "OK" }),
        ])
      );
    });
  }

  async function openJobModal(jobId) {
    try {
      const detail = await apiFetch(`/api/jobs/discovered/${jobId}/`);
      openCustomModal({
        title: `${detail.title}${detail.company_name ? ` — ${detail.company_name}` : ""}`,
        renderBody: (body) => {
          body.appendChild(
            el("div", { className: "meta-kv", style: "margin-bottom: 0.9rem;" }, [
              el("div", { className: "meta-kv-item" }, [
                el("span", { className: "meta-kv-label", textContent: "Discovery Source" }),
                el("span", { className: "meta-kv-value", textContent: (detail.discovered_sources || [detail.primary_source]).join(", ") }),
              ]),
              el("div", { className: "meta-kv-item" }, [
                el("span", { className: "meta-kv-label", textContent: "Application Destination" }),
                el("span", {
                  className: "meta-kv-value",
                  textContent: `${detail.destination_type.replace(/_/g, " ")}${detail.destination_source ? ` (${detail.destination_source})` : ""}`,
                }),
              ]),
              el("div", { className: "meta-kv-item" }, [
                el("span", { className: "meta-kv-label", textContent: "Location (filter metadata)" }),
                el("span", { className: "meta-kv-value", textContent: detail.location || "Unknown" }),
              ]),
              el("div", { className: "meta-kv-item" }, [
                el("span", { className: "meta-kv-label", textContent: "Salary / Work Mode" }),
                el("span", {
                  className: "meta-kv-value",
                  textContent: `${detail.salary_text || "Unknown"} · ${detail.work_arrangement}`,
                }),
              ]),
            ])
          );

          if (detail.required_skills && detail.required_skills.length) {
            body.appendChild(el("div", { className: "meta-kv-label", textContent: "Detected Technical Terms" }));
            body.appendChild(
              el(
                "div",
                { className: "chip-list", style: "margin: 0.35rem 0 0.85rem;" },
                detail.required_skills.map((s) => el("span", { className: "chip", textContent: s }))
              )
            );
          }

          const linkRow = el("div", { className: "action-row", style: "margin-bottom: 0.85rem;" });
          const origHref = safeHttpsUrl(detail.canonical_url);
          if (origHref) {
            linkRow.appendChild(
              el("a", {
                href: origHref,
                target: "_blank",
                rel: "noopener noreferrer",
                className: "btn btn-secondary btn-sm",
                textContent: "Original Listing",
              })
            );
          }
          const appHref = safeHttpsUrl(detail.application_url);
          if (appHref) {
            linkRow.appendChild(
              el("a", {
                href: appHref,
                target: "_blank",
                rel: "noopener noreferrer",
                className: "btn btn-primary btn-sm",
                textContent: "Application Destination",
              })
            );
          }
          body.appendChild(linkRow);

          body.appendChild(el("div", { className: "meta-kv-label", textContent: "Original Job Description" }));
          body.appendChild(
            el("p", {
              className: "muted",
              style: "white-space: pre-wrap; max-height: 220px; overflow-y: auto; border: 1px solid var(--border); padding: 0.75rem; border-radius: 6px;",
              textContent: detail.description || "Job description was missing from the source listing.",
            })
          );

          if (detail.source_listings && detail.source_listings.length) {
            body.appendChild(el("div", { className: "meta-kv-label", textContent: "Source Sightings" }));
            body.appendChild(
              el(
                "ul",
                { className: "plain-list", style: "margin-top: 0.35rem;" },
                detail.source_listings.map((sl) =>
                  el("li", { textContent: `${sl.source} · ID: ${sl.external_id || "—"} · Last seen: ${formatDate(sl.last_seen_at)}` })
                )
              )
            );
          }

          if (detail.analysis_id) {
            body.appendChild(
              el("div", {
                className: "banner banner--info",
                style: "margin-top: 0.75rem;",
                textContent: `Phase 6 JD Analysis status: ${detail.analysis_status || "linked"} (inspect full structured requirements on the JD Analysis page).`,
              })
            );
          }
        },
      });
    } catch (err) {
      showBanner(banner, err.message, "error");
    }
  }

  async function refreshListing(jobId) {
    clearBanner(banner);
    try {
      const res = await apiFetch(`/api/jobs/discovered/${jobId}/refresh/`, { method: "POST" });
      showBanner(banner, `Listing refreshed (${res.refresh_action}).`, "success");
      await loadJobs();
    } catch (err) {
      showBanner(banner, err.message, "error");
    }
  }

  async function loadJobs({ quiet = false } = {}) {
    if (!quiet) jobsLoading.classList.remove("hidden");
    try {
      const params = new URLSearchParams();
      params.set("page", String(state.page));
      ["q", "source", "company", "location", "work_arrangement", "employment_type", "description_status", "eligibility", "priority", "min_score", "evaluation_status"].forEach((name) => {
        const val = filterForm.elements[name].value.trim();
        if (val) params.set(name, val);
      });

      const payload = await apiFetch(`/api/jobs/discovered/?${params.toString()}`);
      const jobs = payload.results || [];
      updateEvaluationPolling(jobs);
      document.getElementById("jobs-count-label").textContent = `${payload.count || 0} matching job(s)`;

      jobsListEl.textContent = "";
      jobsEmpty.classList.toggle("hidden", jobs.length > 0);

      jobs.forEach((job) => {
        const origHref = safeHttpsUrl(job.canonical_url);
        const appHref = safeHttpsUrl(job.application_url);
        const ev = job.evaluation_summary;
        const prep = job.preparation_summary;

        const badges = el("div", { className: "badge-row" }, [
          el("span", { className: "badge badge--preferred", textContent: `Source: ${(job.discovered_sources || [job.primary_source]).join(", ")}` }),
          el("span", {
            className: `badge ${job.description_status === "available" ? "badge--completed" : "badge--unknown"}`,
            textContent: job.description_status === "available" ? "Description ready" : "Missing description",
          }),
          job.work_arrangement && job.work_arrangement !== "unknown"
            ? el("span", { className: "badge badge--informational", textContent: job.work_arrangement })
            : el("span", { className: "badge badge--unknown", textContent: "work mode unknown" }),
        ]);

        if (ev) {
          if (ev.effective_status === "pending" || ev.effective_status === "processing") {
            badges.appendChild(el("span", { className: "badge badge--processing", textContent: `Evaluation ${ev.effective_status}` }));
          } else if (ev.effective_status === "failed") {
            badges.appendChild(el("span", { className: "badge badge--failed", textContent: "Evaluation failed" }));
          } else {
            badges.appendChild(el("span", { className: `badge ${eligibilityBadgeClass(ev.eligibility_status)}`, textContent: ev.eligibility_status === "unknown" ? "Eligibility unknown" : ev.eligibility_status }));
            if (ev.suitability_score !== null && ev.suitability_score !== undefined) {
              badges.appendChild(
                el("span", {
                  className: `badge ${ev.is_provisional ? "badge--processing" : "badge--completed"}`,
                  textContent: `Suitability ${Number(ev.suitability_score).toFixed(0)}% (${ev.is_provisional ? `Provisional · ${Number(ev.completeness_pct).toFixed(0)}%` : "Verified"})`,
                })
              );
            }
            badges.appendChild(
              el("span", {
                className: `badge ${priorityBadgeClass(ev.priority_category)}`,
                textContent: `Priority: ${ev.priority_category.replace(/_/g, " ")}`,
              })
            );
            if (ev.is_stale) {
              badges.appendChild(el("span", { className: "badge badge--stale", textContent: "Stale evaluation" }));
            }
          }
        }

        if (prep) {
          const prepCls =
            prep.status === "ready"
              ? "badge--completed"
              : prep.status === "blocked" || prep.status === "failed"
              ? "badge--failed"
              : prep.status === "stale"
              ? "badge--stale"
              : "badge--processing";
          badges.appendChild(el("span", { className: `badge ${prepCls}`, textContent: `Prep: ${prep.status.replace(/_/g, " ")}` }));
        }

        const metaText = [
          job.company_name || "Company unknown",
          job.location || "Location unknown",
          job.employment_type === "unknown" ? "Employment unknown" : job.employment_type.replace(/_/g, " "),
          job.salary_text ? `Salary: ${job.salary_text}` : "Salary unknown",
          `Destination: ${job.destination_type.replace(/_/g, " ")}`,
        ].join(" · ");

        const evalBtnLabel = !ev ? "Evaluate Fit" : ev.effective_status === "failed" ? "Retry Evaluation" : "Re-evaluate";
        const isEvalBusy = Boolean(ev && ["pending", "processing"].includes(ev.effective_status));

        const actions = el("div", { className: "entry-actions" }, [
          el("button", {
            type: "button",
            className: "btn btn-primary btn-sm",
            textContent: "View Details",
            onClick: () => openJobModal(job.id),
          }),
          el("button", {
            type: "button",
            className: "btn btn-secondary btn-sm",
            textContent: evalBtnLabel,
            disabled: isEvalBusy ? "disabled" : null,
            onClick: () => triggerEvaluation(job.id, { refresh: Boolean(ev), retry: Boolean(ev && ev.effective_status === "failed") }),
          }),
          ev && ["completed", "stale", "failed"].includes(ev.effective_status)
            ? el("button", {
                type: "button",
                className: "btn btn-secondary btn-sm",
                textContent: "View Evaluation",
                onClick: () => openEvaluationModal(job.id, job.title),
              })
            : null,
          el("a", {
            href: `/jobs/${job.id}/prepare/`,
            className: "btn btn-secondary btn-sm",
            textContent: prep ? "Review Preparation" : "Prepare Application",
          }),
          origHref
            ? el("a", {
                href: origHref,
                target: "_blank",
                rel: "noopener noreferrer",
                className: "btn btn-secondary btn-sm",
                textContent: "Original Listing",
              })
            : null,
          appHref && appHref !== origHref
            ? el("a", {
                href: appHref,
                target: "_blank",
                rel: "noopener noreferrer",
                className: "btn btn-secondary btn-sm",
                textContent: "Application Site",
              })
            : null,
          el("button", {
            type: "button",
            className: "btn btn-secondary btn-sm",
            textContent: "Refresh Listing",
            onClick: () => refreshListing(job.id),
          }),
        ]);

        jobsListEl.appendChild(
          el("article", { className: "entry-card" }, [
            el("div", { className: "entry-card-top" }, [
              el("div", {}, [
                el("div", { className: "entry-title", textContent: job.title }),
                el("div", { className: "muted", textContent: metaText }),
              ]),
              badges,
            ]),
            actions,
          ])
        );
      });

      const hasPrev = Boolean(payload.previous);
      const hasNext = Boolean(payload.next);
      paginationEl.classList.toggle("hidden", !hasPrev && !hasNext);
      prevBtn.disabled = !hasPrev;
      nextBtn.disabled = !hasNext;
      pageLabel.textContent = `Page ${state.page}`;
    } catch (err) {
      showBanner(banner, err.message, "error");
    } finally {
      jobsLoading.classList.add("hidden");
    }
  }

  async function loadAll({ quiet = false } = {}) {
    try {
      const [catalogPayload, schedule, runs] = await Promise.all([
        apiFetch("/api/jobs/discovery/connectors/"),
        apiFetch("/api/jobs/discovery/schedule/"),
        apiFetch("/api/jobs/discovery/runs/"),
      ]);
      renderConnectorCatalog(catalogPayload);
      renderSchedule(schedule);
      renderLatestRun(runs);
      updatePolling(runs);
      await loadJobs({ quiet });
    } catch (err) {
      showBanner(banner, err.message, "error");
    }
  }

  function selectedEnabledSources() {
    return Array.from(scheduleForm.querySelectorAll('input[name="enabled_sources"]:checked')).map((el) => el.value);
  }

  scheduleForm.addEventListener("submit", async (e) => {
    e.preventDefault();
    clearBanner(banner);
    const urls = scheduleForm.elements.company_urls.value
      .split(/\r?\n/)
      .map((u) => u.trim())
      .filter(Boolean);
    const payload = {
      interval_minutes: Number(scheduleForm.elements.interval_minutes.value),
      enabled_sources: selectedEnabledSources(),
      source_configs: { company_portal: { urls } },
      run_ai_analysis: scheduleForm.elements.run_ai_analysis.checked,
    };
    try {
      const updated = await apiFetch("/api/jobs/discovery/schedule/", {
        method: "PATCH",
        headers: { "Content-Type": "application/json" },
        body: JSON.stringify(payload),
      });
      renderSchedule(updated);
      showBanner(banner, "Discovery schedule and source settings saved.", "success");
      await loadAll({ quiet: true });
    } catch (err) {
      showBanner(banner, err.message, "error");
    }
  });

  pauseBtn.addEventListener("click", async () => {
    try {
      renderSchedule(await apiFetch("/api/jobs/discovery/schedule/pause/", { method: "POST" }));
      showBanner(banner, "Scheduled job discovery paused.", "info");
    } catch (err) {
      showBanner(banner, err.message, "error");
    }
  });

  resumeBtn.addEventListener("click", async () => {
    try {
      renderSchedule(await apiFetch("/api/jobs/discovery/schedule/resume/", { method: "POST" }));
      showBanner(banner, "Scheduled job discovery resumed.", "success");
    } catch (err) {
      showBanner(banner, err.message, "error");
    }
  });

  discoverNowBtn.addEventListener("click", async () => {
    clearBanner(banner);
    const chosen = selectedEnabledSources();
    try {
      const run = await apiFetch("/api/jobs/discovery/runs/", {
        method: "POST",
        headers: { "Content-Type": "application/json" },
        body: JSON.stringify(chosen.length ? { sources: chosen } : {}),
      });
      showBanner(banner, `Job discovery run queued (${run.sources_requested.join(", ")}).`, "info");
      await loadAll({ quiet: true });
    } catch (err) {
      showBanner(banner, err.message, "error");
    }
  });

  refreshBtn.addEventListener("click", () => loadAll());

  filterForm.addEventListener("submit", (e) => {
    e.preventDefault();
    state.page = 1;
    loadJobs();
  });

  document.getElementById("clear-filters-btn").addEventListener("click", () => {
    filterForm.reset();
    state.page = 1;
    loadJobs();
  });

  prevBtn.addEventListener("click", () => {
    if (state.page > 1) {
      state.page -= 1;
      loadJobs();
    }
  });
  nextBtn.addEventListener("click", () => {
    state.page += 1;
    loadJobs();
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
