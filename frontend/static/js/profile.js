"use strict";

(function () {
  const { apiFetch, showBanner, clearBanner, el, openCustomModal, confirmModal, initSession } = window.HireFlow;

  const banner = document.getElementById("status-banner");
  const authGate = document.getElementById("auth-gate");
  const workspace = document.getElementById("profile-workspace");
  const personalForm = document.getElementById("personal-form");
  const stateHintEl = document.getElementById("profile-state-hint");
  const tabBarEl = document.getElementById("section-tabs");
  const itemsContainer = document.getElementById("section-items-container");
  const addItemBtn = document.getElementById("add-section-item-btn");

  const SECTIONS = [
    {
      key: "skills",
      profileField: "skills",
      label: "Skills",
      singular: "Skill",
      titleField: "name",
      meta: (item) => `${item.category.replace("_", " ")}${item.proficiency ? ` · ${item.proficiency}` : ""}${item.years_of_experience ? ` · ${item.years_of_experience} yrs` : ""}`,
      fields: [
        { name: "name", label: "Skill name *", type: "text", required: true, maxLength: 100 },
        { name: "category", label: "Category", type: "select", options: [["technical", "Technical"], ["non_technical", "Non-Technical"]] },
        { name: "proficiency", label: "Proficiency", type: "select", options: [["", "Not specified"], ["beginner", "Beginner"], ["intermediate", "Intermediate"], ["advanced", "Advanced"], ["expert", "Expert"]] },
        { name: "years_of_experience", label: "Years of experience", type: "number", step: "0.5", min: "0", max: "60" },
      ],
    },
    {
      key: "educations",
      profileField: "educations",
      label: "Education",
      singular: "Education",
      titleField: "degree",
      meta: (item) => `${item.institution}${item.field_of_study ? ` · ${item.field_of_study}` : ""}${item.grade ? ` · ${item.grade}` : ""}`,
      fields: [
        { name: "institution", label: "Institution *", type: "text", required: true, maxLength: 200 },
        { name: "degree", label: "Degree *", type: "text", required: true, maxLength: 150 },
        { name: "field_of_study", label: "Field of study", type: "text", maxLength: 150 },
        { name: "start_date", label: "Start date", type: "date" },
        { name: "end_date", label: "End date", type: "date", disabledWhenChecked: "is_current" },
        { name: "is_current", label: "Currently studying here", type: "checkbox" },
        { name: "grade", label: "Grade / CGPA", type: "text", maxLength: 50 },
        { name: "description", label: "Description", type: "textarea" },
      ],
    },
    {
      key: "experiences",
      profileField: "experiences",
      label: "Work Experience",
      singular: "Experience",
      titleField: "role_title",
      meta: (item) => `${item.company_name}${item.location ? ` · ${item.location}` : ""}${item.work_mode ? ` · ${item.work_mode}` : ""}`,
      fields: [
        { name: "company_name", label: "Company *", type: "text", required: true, maxLength: 200 },
        { name: "role_title", label: "Role title *", type: "text", required: true, maxLength: 150 },
        { name: "location", label: "Location", type: "text", maxLength: 150 },
        { name: "work_mode", label: "Work mode", type: "select", options: [["", "Not specified"], ["remote", "Remote"], ["hybrid", "Hybrid"], ["onsite", "On-site"]] },
        { name: "start_date", label: "Start date", type: "date" },
        { name: "end_date", label: "End date", type: "date", disabledWhenChecked: "is_current" },
        { name: "is_current", label: "Currently working here", type: "checkbox" },
        { name: "description", label: "Description", type: "textarea" },
      ],
    },
    {
      key: "internships",
      profileField: "internships",
      label: "Internships",
      singular: "Internship",
      titleField: "role_title",
      meta: (item) => `${item.company_name}${item.location ? ` · ${item.location}` : ""}`,
      fields: [
        { name: "company_name", label: "Company *", type: "text", required: true, maxLength: 200 },
        { name: "role_title", label: "Role title *", type: "text", required: true, maxLength: 150 },
        { name: "location", label: "Location", type: "text", maxLength: 150 },
        { name: "work_mode", label: "Work mode", type: "select", options: [["", "Not specified"], ["remote", "Remote"], ["hybrid", "Hybrid"], ["onsite", "On-site"]] },
        { name: "start_date", label: "Start date", type: "date" },
        { name: "end_date", label: "End date", type: "date", disabledWhenChecked: "is_current" },
        { name: "is_current", label: "Currently ongoing", type: "checkbox" },
        { name: "description", label: "Description", type: "textarea" },
      ],
    },
    {
      key: "projects",
      profileField: "projects",
      label: "Projects",
      singular: "Project",
      titleField: "title",
      meta: (item) => `${item.role ? `${item.role} · ` : ""}${(item.tech_stack || []).join(", ") || "No stack listed"}`,
      fields: [
        { name: "title", label: "Project title *", type: "text", required: true, maxLength: 200 },
        { name: "role", label: "Your role", type: "text", maxLength: 150 },
        { name: "tech_stack", label: "Tech stack (comma-separated)", type: "csv" },
        { name: "project_url", label: "Live URL", type: "url" },
        { name: "repo_url", label: "Repository URL", type: "url" },
        { name: "start_date", label: "Start date", type: "date" },
        { name: "end_date", label: "End date", type: "date", disabledWhenChecked: "is_ongoing" },
        { name: "is_ongoing", label: "Ongoing project", type: "checkbox" },
        { name: "description", label: "Description", type: "textarea" },
      ],
    },
    {
      key: "certifications",
      profileField: "certifications",
      label: "Certifications",
      singular: "Certification",
      titleField: "name",
      meta: (item) => `${item.issuing_organization}${item.issue_date ? ` · Issued ${item.issue_date}` : ""}`,
      fields: [
        { name: "name", label: "Certification name *", type: "text", required: true, maxLength: 200 },
        { name: "issuing_organization", label: "Issuing organization *", type: "text", required: true, maxLength: 200 },
        { name: "issue_date", label: "Issue date", type: "date" },
        { name: "expiration_date", label: "Expiration date", type: "date", disabledWhenChecked: "does_not_expire" },
        { name: "does_not_expire", label: "Does not expire", type: "checkbox" },
        { name: "credential_id", label: "Credential ID", type: "text", maxLength: 150 },
        { name: "credential_url", label: "Credential URL", type: "url" },
      ],
    },
    {
      key: "languages",
      profileField: "languages",
      label: "Languages",
      singular: "Language",
      titleField: "name",
      meta: (item) => item.proficiency,
      fields: [
        { name: "name", label: "Language *", type: "text", required: true, maxLength: 80 },
        { name: "proficiency", label: "Proficiency", type: "select", options: [["basic", "Basic"], ["conversational", "Conversational"], ["fluent", "Fluent"], ["native", "Native"]] },
      ],
    },
  ];

  const PERSONAL_FIELDS = [
    "full_name",
    "headline",
    "phone",
    "contact_email",
    "city",
    "state",
    "country",
    "linkedin_url",
    "github_url",
    "portfolio_url",
    "other_url",
    "summary",
  ];

  const state = {
    profile: null,
    activeSection: "skills",
  };

  function getActiveSection() {
    return SECTIONS.find((s) => s.key === state.activeSection) || SECTIONS[0];
  }

  function populatePersonalForm() {
    const p = state.profile || {};
    PERSONAL_FIELDS.forEach((field) => {
      personalForm.elements[field].value = p[field] || "";
    });
    if (state.profile) {
      stateHintEl.textContent = `Last updated ${new Date(state.profile.updated_at).toLocaleString()}`;
      addItemBtn.disabled = false;
    } else {
      stateHintEl.textContent = "Not created yet — save Full Name to initialize your profile.";
      addItemBtn.disabled = true;
    }
  }

  function renderTabs() {
    tabBarEl.textContent = "";
    SECTIONS.forEach((sec) => {
      const count = state.profile ? (state.profile[sec.profileField] || []).length : 0;
      const active = sec.key === state.activeSection;
      const btn = el("button", {
        type: "button",
        role: "tab",
        "aria-selected": active ? "true" : "false",
        className: `btn btn-secondary btn-sm${active ? " active" : ""}`,
        textContent: `${sec.label} (${count})`,
        onClick: () => {
          state.activeSection = sec.key;
          renderTabs();
          renderItems();
        },
      });
      tabBarEl.appendChild(btn);
    });
  }

  function renderItems() {
    const sec = getActiveSection();
    itemsContainer.textContent = "";
    if (!state.profile) {
      itemsContainer.appendChild(
        el("div", {
          className: "empty-state",
          textContent: "Save your personal profile above before adding section entries.",
        })
      );
      return;
    }

    const items = state.profile[sec.profileField] || [];
    if (!items.length) {
      itemsContainer.appendChild(
        el("div", {
          className: "empty-state",
          textContent: `No ${sec.label.toLowerCase()} added yet. Click "Add Entry" to create one.`,
        })
      );
      return;
    }

    const grid = el("div", { className: "entry-grid" });
    items.forEach((item) => {
      const card = el("article", { className: "entry-card" }, [
        el("div", { className: "entry-card-top" }, [
          el("div", {}, [
            el("div", { className: "entry-title", textContent: item[sec.titleField] }),
            el("div", { className: "muted", textContent: sec.meta(item) }),
          ]),
          el("span", { className: "badge", textContent: item.is_verified ? "Verified" : item.source }),
        ]),
        item.description ? el("p", { className: "muted", style: "margin: 0.5rem 0 0;", textContent: item.description }) : null,
        el("div", { className: "entry-actions" }, [
          el("button", {
            type: "button",
            className: "btn btn-secondary btn-sm",
            textContent: "Edit",
            onClick: () => openSectionModal(sec, item),
          }),
          el("button", {
            type: "button",
            className: "btn btn-danger btn-sm",
            textContent: "Delete",
            onClick: () => deleteSectionItem(sec, item),
          }),
        ]),
      ]);
      grid.appendChild(card);
    });
    itemsContainer.appendChild(grid);
  }

  function openSectionModal(sec, existing = null) {
    openCustomModal({
      title: existing ? `Edit ${sec.singular}` : `Add ${sec.singular}`,
      renderBody: (body, close) => {
        const errorBox = el("div", { className: "banner banner--error hidden" });
        const form = el("form", { className: "stack-form" });
        const grid = el("div", { className: "form-grid" });
        const inputs = {};

        sec.fields.forEach((f) => {
          let input;
          if (f.type === "select") {
            input = el("select", { name: f.name });
            f.options.forEach(([val, lbl]) => {
              input.appendChild(el("option", { value: val, textContent: lbl }));
            });
            input.value = existing && existing[f.name] !== undefined ? String(existing[f.name]) : f.options[0][0];
          } else if (f.type === "textarea") {
            input = el("textarea", { name: f.name, rows: "3" });
            input.value = existing ? existing[f.name] || "" : "";
          } else if (f.type === "checkbox") {
            input = el("input", { type: "checkbox", name: f.name });
            input.checked = Boolean(existing && existing[f.name]);
          } else {
            input = el("input", {
              type: f.type === "csv" ? "text" : f.type,
              name: f.name,
            });
            if (f.required) input.required = true;
            if (f.maxLength) input.maxLength = f.maxLength;
            if (f.step) input.step = f.step;
            if (f.min) input.min = f.min;
            if (f.max) input.max = f.max;
            if (f.type === "csv") {
              input.value = existing && Array.isArray(existing[f.name]) ? existing[f.name].join(", ") : "";
            } else {
              input.value = existing && existing[f.name] !== null && existing[f.name] !== undefined ? existing[f.name] : "";
            }
          }
          inputs[f.name] = input;

          if (f.type === "checkbox") {
            grid.appendChild(el("label", { className: "checkbox-row span-all" }, [input, f.label]));
          } else {
            const label = el("label", { className: f.type === "textarea" ? "span-all" : "" }, [f.label, input]);
            grid.appendChild(label);
          }
        });

        sec.fields.forEach((f) => {
          if (!f.disabledWhenChecked) return;
          const toggle = inputs[f.disabledWhenChecked];
          const target = inputs[f.name];
          const sync = () => {
            target.disabled = toggle.checked;
            if (toggle.checked) target.value = "";
          };
          toggle.addEventListener("change", sync);
          sync();
        });

        const submitBtn = el("button", { type: "submit", className: "btn btn-primary", textContent: existing ? "Save Changes" : "Add Entry" });
        form.appendChild(errorBox);
        form.appendChild(grid);
        form.appendChild(
          el("div", { className: "hf-modal-actions" }, [
            el("button", { type: "button", className: "btn btn-secondary", textContent: "Cancel", onClick: () => close(null) }),
            submitBtn,
          ])
        );

        form.addEventListener("submit", async (e) => {
          e.preventDefault();
          clearBanner(errorBox);
          submitBtn.disabled = true;
          const payload = {};
          sec.fields.forEach((f) => {
            const input = inputs[f.name];
            if (f.type === "checkbox") payload[f.name] = input.checked;
            else if (f.type === "csv") payload[f.name] = input.value.split(",").map((s) => s.trim()).filter(Boolean);
            else if (f.type === "date" || f.type === "number") payload[f.name] = input.value ? input.value : null;
            else payload[f.name] = input.value.trim();
          });

          try {
            const url = existing ? `/api/profile/${sec.key}/${existing.id}/` : `/api/profile/${sec.key}/`;
            await apiFetch(url, {
              method: existing ? "PATCH" : "POST",
              headers: { "Content-Type": "application/json" },
              body: JSON.stringify(payload),
            });
            close(true);
            showBanner(banner, existing ? `${sec.singular} updated.` : `${sec.singular} added.`, "success");
            await loadProfile();
          } catch (err) {
            showBanner(errorBox, err.message, "error");
          } finally {
            submitBtn.disabled = false;
          }
        });

        body.appendChild(form);
      },
    });
  }

  async function deleteSectionItem(sec, item) {
    const confirmed = await confirmModal({
      title: `Delete ${sec.singular}`,
      message: `Remove "${item[sec.titleField]}" from your Candidate Profile?`,
      confirmLabel: "Delete",
      danger: true,
    });
    if (!confirmed) return;
    try {
      await apiFetch(`/api/profile/${sec.key}/${item.id}/`, { method: "DELETE" });
      showBanner(banner, `${sec.singular} removed.`, "success");
      await loadProfile();
    } catch (err) {
      showBanner(banner, err.message, "error");
    }
  }

  async function loadProfile() {
    try {
      state.profile = await apiFetch("/api/profile/");
    } catch (err) {
      if (err.status === 404) {
        state.profile = null;
      } else {
        throw err;
      }
    }
    populatePersonalForm();
    renderTabs();
    renderItems();
  }

  personalForm.addEventListener("submit", async (e) => {
    e.preventDefault();
    clearBanner(banner);
    const submitBtn = document.getElementById("save-personal-btn");
    submitBtn.disabled = true;
    const payload = {};
    PERSONAL_FIELDS.forEach((field) => {
      payload[field] = personalForm.elements[field].value.trim();
    });

    try {
      const creating = state.profile === null;
      state.profile = await apiFetch("/api/profile/", {
        method: creating ? "POST" : "PATCH",
        headers: { "Content-Type": "application/json" },
        body: JSON.stringify(payload),
      });
      populatePersonalForm();
      renderTabs();
      renderItems();
      showBanner(banner, creating ? "Candidate profile created." : "Candidate profile updated.", "success");
    } catch (err) {
      showBanner(banner, err.message, "error");
    } finally {
      submitBtn.disabled = false;
    }
  });

  addItemBtn.addEventListener("click", () => openSectionModal(getActiveSection(), null));

  initSession()
    .then(async (user) => {
      if (!user) {
        authGate.classList.remove("hidden");
        return;
      }
      workspace.classList.remove("hidden");
      await loadProfile();
    })
    .catch((err) => showBanner(banner, err.message, "error"));
})();
