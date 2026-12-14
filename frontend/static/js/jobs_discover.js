"use strict";

(function () {
  const { apiFetch, showBanner, clearBanner, el, openCustomModal, initSession } = window.HireFlow;

  const state = {
    connectors: [],
    schedule: null,
    page: 1,
    pollTimer: null,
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
      ["q", "source", "company", "location", "work_arrangement", "employment_type", "description_status"].forEach((name) => {
        const val = filterForm.elements[name].value.trim();
        if (val) params.set(name, val);
      });

      const payload = await apiFetch(`/api/jobs/discovered/?${params.toString()}`);
      const jobs = payload.results || [];
      document.getElementById("jobs-count-label").textContent = `${payload.count || 0} matching job(s)`;

      jobsListEl.textContent = "";
      jobsEmpty.classList.toggle("hidden", jobs.length > 0);

      jobs.forEach((job) => {
        const origHref = safeHttpsUrl(job.canonical_url);
        const appHref = safeHttpsUrl(job.application_url);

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

        const metaText = [
          job.company_name || "Company unknown",
          job.location || "Location unknown",
          job.employment_type === "unknown" ? "Employment unknown" : job.employment_type.replace(/_/g, " "),
          job.salary_text ? `Salary: ${job.salary_text}` : "Salary unknown",
          `Destination: ${job.destination_type.replace(/_/g, " ")}`,
        ].join(" · ");

        const actions = el("div", { className: "entry-actions" }, [
          el("button", {
            type: "button",
            className: "btn btn-primary btn-sm",
            textContent: "View Details",
            onClick: () => openJobModal(job.id),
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
