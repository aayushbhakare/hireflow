"use strict";

(function () {
  const { apiFetch, initSession, showBanner } = window.HireFlow;
  const guestEl = document.getElementById("overview-guest");
  const authedEl = document.getElementById("overview-authed");
  const banner = document.getElementById("status-banner");

  async function loadSummary() {
    const [profileRes, resumesRes, prefsRes, portalsRes, jdRes, discoverRes] = await Promise.allSettled([
      apiFetch("/api/profile/"),
      apiFetch("/api/resumes/"),
      apiFetch("/api/preferences/"),
      apiFetch("/api/portals/"),
      apiFetch("/api/jobs/analyses/"),
      apiFetch("/api/jobs/discovery/connectors/"),
    ]);

    const profileStatus = document.getElementById("ov-profile-status");
    const profileMeta = document.getElementById("ov-profile-meta");
    if (profileRes.status === "fulfilled") {
      const p = profileRes.value;
      profileStatus.textContent = p.full_name;
      profileMeta.textContent = `${p.skills.length} skills · ${p.educations.length} education · ${p.experiences.length} experience`;
    } else if (profileRes.reason && profileRes.reason.status === 404) {
      profileStatus.textContent = "Not set up";
      profileMeta.textContent = "Create your verified candidate profile.";
    } else {
      profileStatus.textContent = "Unavailable";
    }

    const resumesStatus = document.getElementById("ov-resumes-status");
    const resumesMeta = document.getElementById("ov-resumes-meta");
    if (resumesRes.status === "fulfilled") {
      const list = resumesRes.value;
      const pref = list.find((r) => r.is_preferred);
      resumesStatus.textContent = `${list.length} resume${list.length === 1 ? "" : "s"}`;
      resumesMeta.textContent = pref ? `Preferred: ${pref.title}` : "No preferred resume selected yet.";
    } else {
      resumesStatus.textContent = "Unavailable";
    }

    const prefsStatus = document.getElementById("ov-prefs-status");
    const prefsMeta = document.getElementById("ov-prefs-meta");
    if (prefsRes.status === "fulfilled") {
      const pref = prefsRes.value;
      const rolesCount = (pref.target_roles || []).length;
      prefsStatus.textContent = pref.is_active ? "Active" : "Paused";
      prefsMeta.textContent = `${rolesCount} target role${rolesCount === 1 ? "" : "s"} · ${(pref.work_modes || []).join(", ") || "Any work mode"}`;
    } else if (prefsRes.reason && prefsRes.reason.status === 404) {
      prefsStatus.textContent = "Not configured";
      prefsMeta.textContent = "Add target roles, salary range, and filters.";
    } else {
      prefsStatus.textContent = "Unavailable";
    }

    const portalsStatus = document.getElementById("ov-portals-status");
    const portalsMeta = document.getElementById("ov-portals-meta");
    if (portalsRes.status === "fulfilled") {
      const catalog = portalsRes.value;
      const initiated = catalog.filter((item) => item.connection && item.connection.status !== "disconnected").length;
      const connected = catalog.filter((item) => item.connection && item.connection.status === "connected").length;
      portalsStatus.textContent = `${connected} / ${catalog.length} connected`;
      portalsMeta.textContent = `${initiated} portal${initiated === 1 ? "" : "s"} configured or pending setup.`;
    } else {
      portalsStatus.textContent = "Unavailable";
    }

    const jdStatus = document.getElementById("ov-jd-status");
    const jdMeta = document.getElementById("ov-jd-meta");
    if (jdRes.status === "fulfilled") {
      const analyses = jdRes.value;
      const done = analyses.filter((a) => a.status === "completed").length;
      jdStatus.textContent = `${analyses.length} analyzed`;
      jdMeta.textContent = `${done} completed structured job breakdown${done === 1 ? "" : "s"}.`;
    } else {
      jdStatus.textContent = "Unavailable";
    }

    const discoverStatus = document.getElementById("ov-discover-status");
    const discoverMeta = document.getElementById("ov-discover-meta");
    if (discoverRes.status === "fulfilled") {
      const data = discoverRes.value;
      const supported = (data.connectors || []).filter((c) => c.automated_discovery).length;
      const totalJobs = data.total_discovered_jobs || 0;
      const totalEval = data.total_evaluated_jobs || 0;
      discoverStatus.textContent = `${totalJobs} job${totalJobs === 1 ? "" : "s"}`;
      discoverMeta.textContent = `${totalEval} evaluated · ${supported} automated connector${supported === 1 ? "" : "s"} in registry.`;
    } else {
      discoverStatus.textContent = "Unavailable";
    }
  }

  initSession()
    .then(async (user) => {
      if (!user) {
        guestEl.classList.remove("hidden");
        return;
      }
      authedEl.classList.remove("hidden");
      await loadSummary();
    })
    .catch((err) => {
      guestEl.classList.remove("hidden");
      showBanner(banner, err.message, "error");
    });
})();
