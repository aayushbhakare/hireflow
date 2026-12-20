"use strict";

(function () {
  const { apiFetch, showBanner, clearBanner, el, confirmModal, initSession } = window.HireFlow;

  const ACTIVE_STATUSES = new Set([
    "pending",
    "discovering",
    "evaluating",
    "executing_stage_1",
    "executing_stage_2",
  ]);
  const TERMINAL_STATUSES = new Set(["completed", "partial", "failed", "cancelled"]);

  const state = {
    connectors: [],
    rules: null,
    currentBatch: null,
    report: null,
    dailyQuota: null,
    selectedSources: new Set(),
    pollTimer: null,
  };

  const banner = document.getElementById("status-banner");
  const recoveryBanner = document.getElementById("batch-recovery-banner");
  const authGate = document.getElementById("auth-gate");
  const workspace = document.getElementById("batches-workspace");

  const startBtn = document.getElementById("start-batch-btn");
  const cancelBtn = document.getElementById("cancel-batch-btn");
  const clearBtn = document.getElementById("clear-batch-btn");
  const refreshBtn = document.getElementById("refresh-batch-btn");
  const autoAuthChk = document.getElementById("auto-auth-stage-1-chk");
  const sourcePillsEl = document.getElementById("batch-source-pills");

  const rulesForm = document.getElementById("batch-rules-form");
  const nextSchedLabel = document.getElementById("next-scheduled-label");

  const emptyStateEl = document.getElementById("batch-empty-state");
  const reportBodyEl = document.getElementById("batch-report-body");
  const countsGridEl = document.getElementById("batch-counts-grid");
  const stageBadgeEl = document.getElementById("batch-stage-badge");

  const uncertainSec = document.getElementById("uncertain-alert-section");
  const uncertainListEl = document.getElementById("uncertain-jobs-list");
  const pendingSec = document.getElementById("pending-approval-section");
  const pendingListEl = document.getElementById("pending-approval-list");
  const stage2Sec = document.getElementById("stage-2-panel");
  const remainingTbody = document.getElementById("remaining-jobs-tbody");
  const selectAllRemainingChk = document.getElementById("select-all-remaining-chk");
  const applyAllBtn = document.getElementById("apply-all-remaining-btn");
  const applySelectedBtn = document.getElementById("apply-selected-remaining-btn");
  const skipRemainingBtn = document.getElementById("skip-remaining-btn");
  const outcomesListEl = document.getElementById("execution-outcomes-list");
  const sourcesTbody = document.getElementById("batch-sources-tbody");
  const skippedEmpty = document.getElementById("skipped-empty");
  const skippedWrap = document.getElementById("skipped-table-wrap");
  const skippedTbody = document.getElementById("skipped-jobs-tbody");
  const skippedSummary = document.getElementById("skipped-summary-label");

  function postJson(url, payload) {
    return apiFetch(url, {
      method: "POST",
      headers: { "Content-Type": "application/json" },
      body: JSON.stringify(payload || {}),
    });
  }

  function formatDate(iso) {
    return iso ? new Date(iso).toLocaleString() : "—";
  }

  function batchBadgeClass(statusVal) {
    if (statusVal === "completed") return "badge--completed";
    if (statusVal === "stage_2_ready") return "badge--preferred";
    if (statusVal === "partial") return "badge--needs_reconnection";
    if (statusVal === "failed" || statusVal === "cancelled") return "badge--failed";
    if (ACTIVE_STATUSES.has(statusVal)) return "badge--processing";
    return "badge--unknown";
  }

  function formatReason(reason) {
    return String(reason || "unspecified").replaceAll("_", " ");
  }

  function stopPolling() {
    if (state.pollTimer !== null) {
      clearInterval(state.pollTimer);
      state.pollTimer = null;
    }
  }

  function syncPolling(batch) {
    if (batch && ACTIVE_STATUSES.has(batch.status)) {
      if (state.pollTimer === null) {
        state.pollTimer = setInterval(() => loadBatchState({ quiet: true }), 2500);
      }
    } else {
      stopPolling();
    }
  }

  function makeCountCard(label, value, meta) {
    return el("div", { className: "stat-card" }, [
      el("span", { className: "stat-label", textContent: label }),
      el("span", { className: "stat-value", textContent: String(value) }),
      el("span", { className: "stat-meta", textContent: meta || "" }),
    ]);
  }

  function renderSourceSelector() {
    sourcePillsEl.replaceChildren();
    state.connectors.forEach((conn) => {
      const supported = Boolean(conn.can_discover);
      const checkbox = el("input", {
        type: "checkbox",
        value: conn.key,
        onChange: (e) => {
          if (e.target.checked) state.selectedSources.add(conn.key);
          else state.selectedSources.delete(conn.key);
        },
      });
      checkbox.disabled = !supported;
      checkbox.checked = supported && state.selectedSources.has(conn.key);
      sourcePillsEl.appendChild(
        el("label", { className: "checkbox-row" }, [
          checkbox,
          supported ? conn.name : `${conn.name} (Manual only)`,
        ])
      );
    });
  }

  function renderRulesForm(rules) {
    if (!rules) return;
    rulesForm.elements.min_suitability_score.value = rules.min_suitability_score ?? 60;
    rulesForm.elements.max_applications_per_batch.value = rules.max_applications_per_batch ?? 10;
    rulesForm.elements.max_applications_per_day.value = rules.max_applications_per_day ?? 15;
    rulesForm.elements.max_concurrent_executions.value = rules.max_concurrent_executions ?? 2;
    rulesForm.elements.schedule_interval_minutes.value = String(rules.schedule_interval_minutes ?? 1440);
    rulesForm.elements.require_user_authorization.checked = Boolean(rules.require_user_authorization);
    rulesForm.elements.schedule_enabled.checked = Boolean(rules.schedule_enabled);
    rulesForm.elements.run_ai_evaluation.checked = Boolean(rules.run_ai_evaluation);
    rulesForm.elements.run_ai_answers.checked = Boolean(rules.run_ai_answers);

    const prioSet = new Set(rules.allowed_priorities || ["high"]);
    Array.from(rulesForm.querySelectorAll('input[name="allowed_priorities"]')).forEach((chk) => {
      chk.checked = prioSet.has(chk.value);
    });
    const destSet = new Set(rules.allowed_destinations || ["greenhouse", "lever"]);
    Array.from(rulesForm.querySelectorAll('input[name="allowed_destinations"]')).forEach((chk) => {
      chk.checked = destSet.has(chk.value);
    });

    nextSchedLabel.textContent = rules.schedule_enabled
      ? `Next scheduled run: ${formatDate(rules.next_batch_at)}`
      : "Scheduled batch automation paused.";
  }

  function renderTopStats() {
    const batch = state.currentBatch;
    const report = state.report;
    const quota = state.dailyQuota;

    const statusEl = document.getElementById("stat-batch-status");
    const statusMeta = document.getElementById("stat-batch-meta");
    if (batch) {
      statusEl.textContent = formatReason(batch.status);
      statusMeta.textContent = `Trigger: ${batch.trigger_type} · Started ${formatDate(batch.started_at)}`;
    } else {
      statusEl.textContent = "Idle";
      statusMeta.textContent = "No active temporary batch";
    }

    if (quota) {
      document.getElementById("stat-daily-quota").textContent = `${quota.used_today} / ${quota.max_per_day}`;
      document.getElementById("stat-quota-meta").textContent = `${quota.remaining_today} remaining today (${quota.quota_date})`;
    }

    const conf = report ? report.applications_confirmed : 0;
    const uncert = report ? report.applications_uncertain : 0;
    document.getElementById("stat-confirmed-uncertain").textContent = `${conf} / ${uncert}`;
    document.getElementById("stat-remaining-count").textContent = String(report ? report.remaining_eligible_count : 0);
  }

  function renderBatchItemRow(item, badgeCls, noteText) {
    const prepHref = `/jobs/${item.canonical_job_id}/prepare/`;
    return el("div", { className: "panel panel--compact" }, [
      el("div", { className: "section-header" }, [
        el("div", {}, [
          el("strong", { textContent: `${item.title} — ${item.company_name || "Unknown company"}` }),
          el("div", {
            className: "muted",
            textContent: noteText || `${formatReason(item.reason)}${item.detail ? `: ${item.detail}` : ""}`,
          }),
        ]),
        el("div", { className: "action-row" }, [
          el("span", { className: `badge ${badgeCls}`, textContent: formatReason(item.state) }),
          el("a", { href: prepHref, className: "btn btn-secondary btn-sm", textContent: "Open Preparation" }),
        ]),
      ]),
    ]);
  }

  function renderReport() {
    const batch = state.currentBatch;
    const report = state.report;

    if (!batch || !report) {
      emptyStateEl.classList.remove("hidden");
      reportBodyEl.classList.add("hidden");
      stageBadgeEl.className = "badge badge--unknown";
      stageBadgeEl.textContent = "Idle";
      cancelBtn.classList.add("hidden");
      clearBtn.classList.add("hidden");
      recoveryBanner.classList.add("hidden");
      return;
    }

    emptyStateEl.classList.add("hidden");
    reportBodyEl.classList.remove("hidden");
    stageBadgeEl.className = `badge ${batchBadgeClass(batch.status)}`;
    stageBadgeEl.textContent = formatReason(batch.status);

    const isCancellable = ACTIVE_STATUSES.has(batch.status) || batch.status === "stage_2_ready";
    cancelBtn.classList.toggle("hidden", !isCancellable || Boolean(batch.cancel_requested));

    const hasProtected = report.applications_in_progress > 0 || report.applications_uncertain > 0;
    clearBtn.classList.toggle("hidden", !TERMINAL_STATUSES.has(batch.status) || hasProtected);

    if (batch.error_message) {
      recoveryBanner.textContent = batch.error_message;
      recoveryBanner.classList.remove("hidden");
    } else if (batch.cancel_requested && ACTIVE_STATUSES.has(batch.status)) {
      recoveryBanner.textContent = "Cancellation requested — waiting for active in-flight submission to finalize safely.";
      recoveryBanner.classList.remove("hidden");
    } else {
      recoveryBanner.classList.add("hidden");
    }

    const pb = report.priority_breakdown || {};
    countsGridEl.replaceChildren(
      makeCountCard("Discovered Jobs", report.total_jobs_discovered, `${report.duplicate_jobs} duplicate listings collapsed`),
      makeCountCard("Eligibility (E / I / U)", `${report.eligible_jobs} / ${report.ineligible_jobs} / ${report.unknown_eligibility}`, "Eligible / Ineligible / Unknown"),
      makeCountCard("Priority (H / M / L)", `${pb.high || 0} / ${pb.medium || 0} / ${pb.low || 0}`, "Evaluated Phase 8 priority"),
      makeCountCard("Confirmed", report.applications_confirmed, `${report.applications_failed} failed · ${report.applications_pending_approval} pending approval`),
      makeCountCard("Uncertain", report.applications_uncertain, "Retry-blocked until verified"),
      makeCountCard("Skipped / Excluded", report.jobs_skipped, `${report.remaining_eligible_count} eligible remaining`)
    );

    uncertainListEl.replaceChildren();
    if (report.uncertain_jobs && report.uncertain_jobs.length > 0) {
      uncertainSec.classList.remove("hidden");
      report.uncertain_jobs.forEach((it) => {
        uncertainListEl.appendChild(
          renderBatchItemRow(it, "badge--needs_reconnection", it.detail || "Outcome uncertain — inspect portal before resolving.")
        );
      });
    } else {
      uncertainSec.classList.add("hidden");
    }

    pendingListEl.replaceChildren();
    if (report.pending_approval_jobs && report.pending_approval_jobs.length > 0) {
      pendingSec.classList.remove("hidden");
      report.pending_approval_jobs.forEach((it) => {
        pendingListEl.appendChild(renderBatchItemRow(it, "badge--processing"));
      });
    } else {
      pendingSec.classList.add("hidden");
    }

    remainingTbody.replaceChildren();
    selectAllRemainingChk.checked = false;
    const canDecideStage2 = batch.status === "stage_2_ready" && report.remaining_eligible_jobs.length > 0;
    if (report.remaining_eligible_jobs.length > 0) {
      stage2Sec.classList.remove("hidden");
      report.remaining_eligible_jobs.forEach((it) => {
        const chk = el("input", {
          type: "checkbox",
          className: "remaining-job-chk",
          value: it.item_id,
          dataset: { payloadHash: it.payload_hash || "" },
        });
        chk.disabled = !canDecideStage2;
        remainingTbody.appendChild(
          el("tr", {}, [
            el("td", {}, [chk]),
            el("td", { textContent: it.title }),
            el("td", { textContent: it.company_name || "Unknown" }),
            el("td", { textContent: it.suitability_score !== null ? `${Math.round(it.suitability_score)}%` : "Unknown" }),
            el("td", {}, [el("span", { className: "badge badge--preferred", textContent: it.priority_category })]),
            el("td", { textContent: `${it.destination_connector} (${it.destination_support})` }),
            el("td", { textContent: it.requires_sensitive_ack ? "Needs sensitive review" : (it.preparation_id ? "Prepared" : "Prepared on Stage 2") }),
            el("td", {}, [
              el("a", { href: `/jobs/${it.canonical_job_id}/prepare/`, className: "btn btn-secondary btn-sm", textContent: "Prepare" }),
            ]),
          ])
        );
      });
      applyAllBtn.disabled = !canDecideStage2;
      applySelectedBtn.disabled = !canDecideStage2;
      skipRemainingBtn.disabled = !canDecideStage2;
    } else {
      stage2Sec.classList.add("hidden");
    }

    outcomesListEl.replaceChildren();
    const executedList = [...(report.confirmed_jobs || []), ...(report.failed_jobs || [])];
    if (executedList.length === 0) {
      outcomesListEl.appendChild(el("div", { className: "empty-state", textContent: "No finalized confirmed or failed attempts yet." }));
    } else {
      executedList.forEach((it) => {
        const isOk = it.state === "confirmed";
        const meta = isOk
          ? `Confirmed${it.confirmation_reference ? ` · Ref: ${it.confirmation_reference}` : ""}`
          : `${formatReason(it.reason)}${it.detail ? `: ${it.detail}` : ""}`;
        outcomesListEl.appendChild(renderBatchItemRow(it, isOk ? "badge--completed" : "badge--failed", meta));
      });
    }

    sourcesTbody.replaceChildren();
    (report.source_results || []).forEach((sr) => {
      sourcesTbody.appendChild(
        el("tr", {}, [
          el("td", { textContent: sr.source }),
          el("td", {}, [el("span", { className: `badge ${batchBadgeClass(sr.status)}`, textContent: formatReason(sr.status) })]),
          el("td", { textContent: String(sr.retrieved_count) }),
          el("td", { textContent: String(sr.duplicate_count) }),
          el("td", { textContent: sr.error_message || "OK" }),
        ])
      );
    });

    skippedTbody.replaceChildren();
    const skippedRows = report.jobs_skipped_with_reasons || [];
    skippedSummary.textContent = `${skippedRows.length} total excluded or skipped`;
    if (skippedRows.length === 0) {
      skippedEmpty.classList.remove("hidden");
      skippedWrap.classList.add("hidden");
    } else {
      skippedEmpty.classList.add("hidden");
      skippedWrap.classList.remove("hidden");
      skippedRows.forEach((row) => {
        skippedTbody.appendChild(
          el("tr", {}, [
            el("td", { textContent: row.title }),
            el("td", { textContent: row.company_name || "Unknown" }),
            el("td", { textContent: formatReason(row.state) }),
            el("td", { textContent: formatReason(row.reason) }),
            el("td", { textContent: row.detail || "" }),
          ])
        );
      });
    }
  }

  async function loadConnectorsAndRules() {
    try {
      const [connData, rulesData] = await Promise.all([
        apiFetch("/api/jobs/discovery/connectors/"),
        apiFetch("/api/jobs/batches/rules/"),
      ]);
      if (connData && Array.isArray(connData.connectors)) {
        state.connectors = connData.connectors;
        if (state.selectedSources.size === 0) {
          const savedSources = (rulesData?.rules?.enabled_sources) || [];
          const chosen = savedSources.length > 0
            ? savedSources
            : state.connectors.filter((c) => c.can_discover).map((c) => c.key);
          chosen.forEach((k) => state.selectedSources.add(k));
        }
        renderSourceSelector();
      }
      if (rulesData) {
        state.rules = rulesData.rules;
        state.dailyQuota = rulesData.daily_quota;
        renderRulesForm(state.rules);
      }
    } catch (err) {
      showBanner(banner, err.message, "error");
    }
  }

  async function loadBatchState({ quiet = false } = {}) {
    try {
      const data = await apiFetch("/api/jobs/batches/");
      state.currentBatch = data.current_batch;
      state.report = data.report;
      state.rules = data.rules || state.rules;
      state.dailyQuota = data.daily_quota || state.dailyQuota;
      renderTopStats();
      renderReport();
      syncPolling(state.currentBatch);
    } catch (err) {
      if (!quiet) showBanner(banner, err.message, "error");
    }
  }

  async function handleStartBatch() {
    clearBanner(banner);
    const sources = Array.from(state.selectedSources);
    const payload = { auto_authorize_stage_1: Boolean(autoAuthChk.checked) };
    if (sources.length > 0) payload.sources = sources;

    startBtn.disabled = true;
    try {
      const data = await postJson("/api/jobs/batches/", payload);
      showBanner(banner, "Stage 1 batch started.", "success");
      state.currentBatch = data.batch;
      state.report = data.report;
      renderTopStats();
      renderReport();
      syncPolling(state.currentBatch);
    } catch (err) {
      showBanner(banner, err.message, "error");
    } finally {
      startBtn.disabled = false;
    }
  }

  function buildExpectedHashesMap(onlyItemIds = null) {
    const map = {};
    if (!state.report || !Array.isArray(state.report.remaining_eligible_jobs)) return map;
    state.report.remaining_eligible_jobs.forEach((it) => {
      if (it.payload_hash && (!onlyItemIds || onlyItemIds.includes(it.item_id))) {
        map[it.item_id] = it.payload_hash;
      }
    });
    return map;
  }

  async function confirmStage2AndRun(title, message, endpoint, payloadBuilder) {
    const confirmed = await confirmModal({ title, message, confirmLabel: "Confirm & Execute" });
    if (!confirmed) return;
    clearBanner(banner);
    try {
      const data = await postJson(endpoint, payloadBuilder());
      showBanner(banner, "Stage 2 execution request accepted after revalidation.", "success");
      state.currentBatch = data.batch;
      state.report = data.report;
      renderTopStats();
      renderReport();
      syncPolling(state.currentBatch);
    } catch (err) {
      showBanner(banner, err.message, "error");
    }
  }

  startBtn.addEventListener("click", handleStartBatch);
  refreshBtn.addEventListener("click", () => loadBatchState());

  cancelBtn.addEventListener("click", async () => {
    if (!state.currentBatch) return;
    clearBanner(banner);
    try {
      const data = await postJson(`/api/jobs/batches/${state.currentBatch.id}/cancel/`, {});
      showBanner(banner, "Batch cancellation applied.", "success");
      state.currentBatch = data.batch;
      state.report = data.report;
      renderTopStats();
      renderReport();
      syncPolling(state.currentBatch);
    } catch (err) {
      showBanner(banner, err.message, "error");
    }
  });

  clearBtn.addEventListener("click", async () => {
    if (!state.currentBatch) return;
    clearBanner(banner);
    try {
      await apiFetch(`/api/jobs/batches/${state.currentBatch.id}/`, { method: "DELETE" });
      showBanner(banner, "Temporary batch report cleared.", "success");
      await loadBatchState();
    } catch (err) {
      showBanner(banner, err.message, "error");
    }
  });

  selectAllRemainingChk.addEventListener("change", (e) => {
    Array.from(document.querySelectorAll(".remaining-job-chk")).forEach((chk) => {
      chk.checked = e.target.checked;
    });
  });

  applyAllBtn.addEventListener("click", () => {
    if (!state.currentBatch) return;
    confirmStage2AndRun(
      "Confirm Stage 2: Apply to All Remaining",
      "HireFlow will revalidate eligibility, preparation, hashes, sensitive declarations, portal sessions, and daily limits for each remaining job. Sensitive items pause for manual review.",
      `/api/jobs/batches/${state.currentBatch.id}/apply-all/`,
      () => ({ confirm_execution: true, expected_hashes: buildExpectedHashesMap() })
    );
  });

  applySelectedBtn.addEventListener("click", () => {
    if (!state.currentBatch) return;
    const selectedIds = Array.from(document.querySelectorAll(".remaining-job-chk:checked")).map((c) => c.value);
    if (selectedIds.length === 0) {
      showBanner(banner, "Select at least one remaining eligible job first.", "error");
      return;
    }
    confirmStage2AndRun(
      `Confirm Stage 2: Apply to ${selectedIds.length} Selected Job(s)`,
      "Selected remaining jobs will be revalidated and submitted within your batch and daily limits.",
      `/api/jobs/batches/${state.currentBatch.id}/apply-selected/`,
      () => ({
        item_ids: selectedIds,
        confirm_execution: true,
        expected_hashes: buildExpectedHashesMap(selectedIds),
      })
    );
  });

  skipRemainingBtn.addEventListener("click", async () => {
    if (!state.currentBatch) return;
    clearBanner(banner);
    try {
      const data = await postJson(`/api/jobs/batches/${state.currentBatch.id}/skip-remaining/`, {});
      showBanner(banner, "Remaining eligible jobs skipped for this batch.", "success");
      state.currentBatch = data.batch;
      state.report = data.report;
      renderTopStats();
      renderReport();
    } catch (err) {
      showBanner(banner, err.message, "error");
    }
  });

  rulesForm.addEventListener("submit", async (e) => {
    e.preventDefault();
    clearBanner(banner);
    const allowedPriorities = Array.from(
      rulesForm.querySelectorAll('input[name="allowed_priorities"]:checked')
    ).map((c) => c.value);
    const allowedDestinations = Array.from(
      rulesForm.querySelectorAll('input[name="allowed_destinations"]:checked')
    ).map((c) => c.value);

    const payload = {
      min_suitability_score: Number(rulesForm.elements.min_suitability_score.value),
      max_applications_per_batch: Number(rulesForm.elements.max_applications_per_batch.value),
      max_applications_per_day: Number(rulesForm.elements.max_applications_per_day.value),
      max_concurrent_executions: Number(rulesForm.elements.max_concurrent_executions.value),
      schedule_interval_minutes: Number(rulesForm.elements.schedule_interval_minutes.value),
      allowed_priorities: allowedPriorities,
      allowed_destinations: allowedDestinations,
      require_user_authorization: Boolean(rulesForm.elements.require_user_authorization.checked),
      schedule_enabled: Boolean(rulesForm.elements.schedule_enabled.checked),
      run_ai_evaluation: Boolean(rulesForm.elements.run_ai_evaluation.checked),
      run_ai_answers: Boolean(rulesForm.elements.run_ai_answers.checked),
      enabled_sources: Array.from(state.selectedSources),
    };

    try {
      const data = await apiFetch("/api/jobs/batches/rules/", {
        method: "PATCH",
        headers: { "Content-Type": "application/json" },
        body: JSON.stringify(payload),
      });
      state.rules = data.rules;
      state.dailyQuota = data.daily_quota;
      renderRulesForm(state.rules);
      renderTopStats();
      showBanner(banner, "Batch rules saved.", "success");
    } catch (err) {
      showBanner(banner, err.message, "error");
    }
  });

  window.addEventListener("beforeunload", stopPolling);

  document.addEventListener("DOMContentLoaded", async () => {
    const user = await initSession();
    if (!user) {
      authGate.classList.remove("hidden");
      return;
    }
    workspace.classList.remove("hidden");
    await loadConnectorsAndRules();
    await loadBatchState();
  });
})();
