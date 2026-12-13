"use strict";

(function () {
  const { apiFetch, showBanner, clearBanner, confirmModal, mountTagInput, initSession } = window.HireFlow;

  const banner = document.getElementById("status-banner");
  const authGate = document.getElementById("auth-gate");
  const workspace = document.getElementById("preferences-workspace");
  const form = document.getElementById("preferences-form");
  const statusBadge = document.getElementById("pref-status-badge");
  const deleteBtn = document.getElementById("delete-prefs-btn");
  const saveBtn = document.getElementById("save-prefs-btn");

  const state = {
    exists: false,
    tags: {
      target_roles: mountTagInput(document.getElementById("tag-target_roles"), { placeholder: "e.g. Backend Engineer", maxItems: 20 }),
      preferred_skills: mountTagInput(document.getElementById("tag-preferred_skills"), { placeholder: "e.g. Python, Django", maxItems: 40 }),
      preferred_industries: mountTagInput(document.getElementById("tag-preferred_industries"), { placeholder: "e.g. FinTech, SaaS", maxItems: 20 }),
      preferred_locations: mountTagInput(document.getElementById("tag-preferred_locations"), { placeholder: "e.g. Bengaluru, Remote", maxItems: 20 }),
      excluded_companies: mountTagInput(document.getElementById("tag-excluded_companies"), { placeholder: "Company name to skip", maxItems: 50 }),
    },
  };

  function setStatus(exists, isActive) {
    state.exists = exists;
    deleteBtn.classList.toggle("hidden", !exists);
    if (!exists) {
      statusBadge.className = "badge";
      statusBadge.textContent = "Not configured";
    } else if (isActive) {
      statusBadge.className = "badge badge--completed";
      statusBadge.textContent = "Active";
    } else {
      statusBadge.className = "badge badge--pending";
      statusBadge.textContent = "Paused";
    }
  }

  function populateForm(pref) {
    Object.keys(state.tags).forEach((key) => {
      state.tags[key].setValues(pref ? pref[key] || [] : []);
    });

    const modes = new Set(pref ? pref.work_modes || [] : []);
    form.querySelectorAll('input[name="work_modes"]').forEach((el) => {
      el.checked = modes.has(el.value);
    });

    const empTypes = new Set(pref ? pref.employment_types || [] : []);
    form.querySelectorAll('input[name="employment_types"]').forEach((el) => {
      el.checked = empTypes.has(el.value);
    });

    form.elements.salary_currency.value = pref && pref.salary_currency ? pref.salary_currency : "INR";
    form.elements.salary_min.value = pref && pref.salary_min !== null ? pref.salary_min : "";
    form.elements.salary_max.value = pref && pref.salary_max !== null ? pref.salary_max : "";
    form.elements.experience_level.value = pref ? pref.experience_level || "" : "";
    form.elements.min_experience_years.value = pref && pref.min_experience_years !== null ? pref.min_experience_years : "";
    form.elements.max_experience_years.value = pref && pref.max_experience_years !== null ? pref.max_experience_years : "";
    form.elements.notice_period_days.value = pref && pref.notice_period_days !== null ? pref.notice_period_days : "";
    form.elements.is_active.checked = pref ? Boolean(pref.is_active) : true;

    setStatus(Boolean(pref), pref ? Boolean(pref.is_active) : true);
  }

  async function loadPreferences() {
    try {
      const pref = await apiFetch("/api/preferences/");
      populateForm(pref);
    } catch (err) {
      if (err.status === 404) {
        populateForm(null);
      } else {
        throw err;
      }
    }
  }

  form.addEventListener("submit", async (e) => {
    e.preventDefault();
    clearBanner(banner);
    saveBtn.disabled = true;

    const payload = {
      target_roles: state.tags.target_roles.getValues(),
      preferred_skills: state.tags.preferred_skills.getValues(),
      preferred_industries: state.tags.preferred_industries.getValues(),
      preferred_locations: state.tags.preferred_locations.getValues(),
      excluded_companies: state.tags.excluded_companies.getValues(),
      work_modes: Array.from(form.querySelectorAll('input[name="work_modes"]:checked')).map((el) => el.value),
      employment_types: Array.from(form.querySelectorAll('input[name="employment_types"]:checked')).map((el) => el.value),
      salary_currency: form.elements.salary_currency.value,
      salary_min: form.elements.salary_min.value ? Number(form.elements.salary_min.value) : null,
      salary_max: form.elements.salary_max.value ? Number(form.elements.salary_max.value) : null,
      experience_level: form.elements.experience_level.value,
      min_experience_years: form.elements.min_experience_years.value ? form.elements.min_experience_years.value : null,
      max_experience_years: form.elements.max_experience_years.value ? form.elements.max_experience_years.value : null,
      notice_period_days: form.elements.notice_period_days.value ? Number(form.elements.notice_period_days.value) : null,
      is_active: form.elements.is_active.checked,
    };

    try {
      const saved = await apiFetch("/api/preferences/", {
        method: state.exists ? "PUT" : "POST",
        headers: { "Content-Type": "application/json" },
        body: JSON.stringify(payload),
      });
      populateForm(saved);
      showBanner(banner, "Job preferences saved.", "success");
    } catch (err) {
      showBanner(banner, err.message, "error");
    } finally {
      saveBtn.disabled = false;
    }
  });

  deleteBtn.addEventListener("click", async () => {
    const confirmed = await confirmModal({
      title: "Clear Job Preferences",
      message: "Delete your saved job preferences and start fresh?",
      confirmLabel: "Clear Preferences",
      danger: true,
    });
    if (!confirmed) return;
    try {
      await apiFetch("/api/preferences/", { method: "DELETE" });
      populateForm(null);
      showBanner(banner, "Job preferences deleted.", "success");
    } catch (err) {
      showBanner(banner, err.message, "error");
    }
  });

  initSession()
    .then(async (user) => {
      if (!user) {
        authGate.classList.remove("hidden");
        return;
      }
      workspace.classList.remove("hidden");
      await loadPreferences();
    })
    .catch((err) => showBanner(banner, err.message, "error"));
})();
