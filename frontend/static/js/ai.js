"use strict";

(function () {
  const { apiFetch, showBanner, clearBanner, el, initSession } = window.HireFlow;

  const banner = document.getElementById("status-banner");
  const authGate = document.getElementById("auth-gate");
  const workspace = document.getElementById("ai-workspace");
  const warnBanner = document.getElementById("ai-warning-banner");
  const refreshBtn = document.getElementById("refresh-ai-btn");

  function renderProviderCard(prefix, info) {
    const badge = document.getElementById(`ai-${prefix}-badge`);
    const modelEl = document.getElementById(`ai-${prefix}-model`);
    if (info.configured) {
      badge.className = "badge badge--healthy";
      badge.textContent = "Configured";
      modelEl.textContent = `Model: ${info.model}`;
    } else {
      badge.className = "badge badge--pending";
      badge.textContent = "Unavailable (key not set)";
      modelEl.textContent = `Default model: ${info.default_model}`;
    }
  }

  function renderPolicies(policies) {
    const grid = document.getElementById("ai-policies-grid");
    grid.textContent = "";
    const items = [
      ["Request timeout", `${policies.timeout_seconds}s`],
      ["Transient retries", `${policies.max_retries} max`],
      ["Per-minute limit", `${policies.rate_limit_per_minute} req/min`],
      ["Cache TTL", `${policies.cache_ttl_seconds}s`],
    ];
    items.forEach(([label, value]) => {
      grid.appendChild(
        el("div", { className: "stat-card" }, [
          el("span", { className: "stat-label", textContent: label }),
          el("span", { className: "stat-value", textContent: value }),
        ])
      );
    });
  }

  function renderRecent(records) {
    const emptyEl = document.getElementById("ai-usage-empty");
    const tableWrap = document.getElementById("ai-usage-table-wrap");
    const tbody = document.getElementById("ai-usage-tbody");
    tbody.textContent = "";

    if (!records.length) {
      emptyEl.classList.remove("hidden");
      tableWrap.classList.add("hidden");
      return;
    }

    emptyEl.classList.add("hidden");
    tableWrap.classList.remove("hidden");
    records.forEach((rec) => {
      const tr = el("tr", {}, [
        el("td", { textContent: rec.task_type }),
        el("td", { textContent: rec.prompt_version || "—" }),
        el("td", { textContent: rec.provider || "—" }),
        el("td", { textContent: rec.model_id || "—" }),
        el("td", { textContent: rec.cache_hit ? "cached" : rec.status }),
        el("td", { textContent: String(rec.total_tokens) }),
        el("td", { textContent: `${rec.latency_ms} ms` }),
      ]);
      tbody.appendChild(tr);
    });
  }

  async function loadAIStatus() {
    clearBanner(banner);
    try {
      const data = await apiFetch("/api/ai/status/");
      const providers = data.providers;
      renderProviderCard("gemini", providers.primary);
      renderProviderCard("groq", providers.fallback);
      warnBanner.classList.toggle("hidden", Boolean(providers.any_configured));

      const usage = data.usage;
      document.getElementById("ai-total-requests").textContent = String(usage.total_requests);
      document.getElementById("ai-cache-hits").textContent = `${usage.cache_hits} cache hits`;
      document.getElementById("ai-total-tokens").textContent = String(usage.total_tokens);
      document.getElementById("ai-token-breakdown").textContent = `${usage.input_tokens} in · ${usage.output_tokens} out`;
      document.getElementById("ai-fallbacks").textContent = String(usage.fallback_count);
      document.getElementById("ai-failures").textContent = `${usage.failed_requests} failed`;
      document.getElementById("ai-quota-daily").textContent = `${usage.daily_quota_remaining} / ${providers.policies.daily_request_limit}`;
      document.getElementById("ai-quota-minute").textContent = `Per-minute left: ${usage.minute_quota_remaining}`;

      renderPolicies(providers.policies);
      renderRecent(data.recent_requests || []);
    } catch (err) {
      showBanner(banner, err.message, "error");
    }
  }

  refreshBtn.addEventListener("click", loadAIStatus);

  initSession()
    .then(async (user) => {
      if (!user) {
        authGate.classList.remove("hidden");
        return;
      }
      workspace.classList.remove("hidden");
      await loadAIStatus();
    })
    .catch((err) => showBanner(banner, err.message, "error"));
})();
