"use strict";

(function () {
  const { apiFetch, showBanner, clearBanner, el, openCustomModal, confirmModal, initSession } = window.HireFlow;

  const banner = document.getElementById("status-banner");
  const authGate = document.getElementById("auth-gate");
  const workspace = document.getElementById("portals-workspace");
  const loadingEl = document.getElementById("portals-loading");
  const gridEl = document.getElementById("portals-grid");
  const refreshBtn = document.getElementById("refresh-portals-btn");

  const state = {
    catalog: [],
    resumes: [],
  };

  function statusLabel(conn) {
    if (!conn) return "Not Connected";
    const labels = {
      not_connected: "Not Connected",
      pending_login: "Pending Verification",
      connected: "Connected",
      expired: "Session Expired",
      disconnected: "Disconnected",
      error: "Error",
    };
    return labels[conn.status] || conn.status;
  }

  function badgeClass(conn) {
    if (!conn) return "badge";
    const map = {
      healthy: "badge badge--healthy",
      pending: "badge badge--pending",
      needs_reconnection: "badge badge--needs_reconnection",
      error: "badge badge--error",
      disconnected: "badge",
    };
    return map[conn.health] || "badge";
  }

  function formatTime(iso) {
    return iso ? new Date(iso).toLocaleString() : "Never";
  }

  function renderSummary() {
    document.getElementById("portals-total").textContent = String(state.catalog.length);
    const connected = state.catalog.filter((item) => item.connection && item.connection.status === "connected").length;
    const pending = state.catalog.filter(
      (item) => item.connection && ["pending_login", "expired", "error"].includes(item.connection.status)
    ).length;
    document.getElementById("portals-connected").textContent = String(connected);
    document.getElementById("portals-pending").textContent = String(pending);
  }

  async function initiatePortal(portalKey) {
    clearBanner(banner);
    try {
      await apiFetch("/api/portals/", {
        method: "POST",
        headers: { "Content-Type": "application/json" },
        body: JSON.stringify({ portal: portalKey }),
      });
      showBanner(banner, `Initiated connection setup for ${portalKey}. Verify session before automated use.`, "info");
      await loadData();
    } catch (err) {
      showBanner(banner, err.message, "error");
    }
  }

  async function runPortalAction(connectionId, action, successMsg) {
    clearBanner(banner);
    try {
      const updated = await apiFetch(`/api/portals/${connectionId}/${action}/`, { method: "POST" });
      showBanner(banner, updated.status_message || successMsg, updated.status === "connected" ? "success" : "info");
      await loadData();
    } catch (err) {
      showBanner(banner, err.message, "error");
    }
  }

  async function disconnectPortal(item) {
    const confirmed = await confirmModal({
      title: `Disconnect ${item.name}`,
      message: `Disconnect ${item.name} and delete any stored encrypted session data? Unrelated portals stay unaffected.`,
      confirmLabel: "Disconnect",
      danger: true,
    });
    if (!confirmed) return;
    await runPortalAction(item.connection.id, "disconnect", `${item.name} disconnected.`);
  }

  async function openPortalResumeModal(item) {
    clearBanner(banner);
    try {
      const rState = await apiFetch(`/api/portals/${item.connection.id}/resume-state/`);
      openCustomModal({
        title: `${item.name} — Portal Resume State`,
        renderBody: (body, close) => {
          const errBox = el("div", { className: "banner banner--error hidden" });
          const info = el("div", { className: "meta-kv", style: "margin-bottom: 0.9rem;" }, [
            el("div", { className: "meta-kv-item" }, [
              el("span", { className: "meta-kv-label", textContent: "State" }),
              el("span", { className: "meta-kv-value", textContent: String(rState.status || "unknown").replace(/_/g, " ") }),
            ]),
            el("div", { className: "meta-kv-item" }, [
              el("span", { className: "meta-kv-label", textContent: "Detected / Confirmed Resume" }),
              el("span", { className: "meta-kv-value", textContent: rState.matched_library_resume_title || rState.detected_resume_name || "Unknown" }),
            ]),
            el("div", { className: "meta-kv-item" }, [
              el("span", { className: "meta-kv-label", textContent: "Source / Provenance" }),
              el("span", {
                className: "meta-kv-value",
                textContent: (rState.provenance_label || rState.source_method || "Unverified") +
                  (rState.user_confirmed_at ? ` · ${new Date(rState.user_confirmed_at).toLocaleString()}` : ""),
              }),
            ]),
          ]);
          body.appendChild(info);
          body.appendChild(el("p", { className: "muted", textContent: (rState.comparison && rState.comparison.explanation) || rState.comparison_notes || "" }));

          const form = el("form", { className: "stack-form", style: "margin-top: 0.9rem;" });
          const statusSel = el("select", { name: "status" }, [
            el("option", { value: "known", textContent: "Known — uploaded on portal profile" }),
            el("option", { value: "not_applicable", textContent: "Not applicable — per-application upload" }),
            el("option", { value: "unknown", textContent: "Unknown / Unverified" }),
          ]);
          statusSel.value = rState.status === "not_applicable" ? "not_applicable" : "known";
          const libSel = el("select", { name: "matched_library_resume_id" }, [
            el("option", { value: "", textContent: "Not linked to Library" }),
            ...state.resumes.map((r) => el("option", { value: r.id, textContent: r.title })),
          ]);
          if (rState.matched_library_resume_id) libSel.value = rState.matched_library_resume_id;
          const nameInput = el("input", {
            type: "text",
            name: "detected_resume_name",
            maxLength: "255",
            value: rState.detected_resume_name || "",
            placeholder: "Resume filename/title on this portal",
          });
          const saveBtn = el("button", { type: "submit", className: "btn btn-primary", textContent: "Confirm State" });
          form.appendChild(errBox);
          form.appendChild(el("label", {}, ["Portal resume state", statusSel]));
          form.appendChild(el("label", {}, ["Linked library resume", libSel]));
          form.appendChild(el("label", {}, ["Portal resume title", nameInput]));
          form.appendChild(
            el("div", { className: "hf-modal-actions" }, [
              el("button", { type: "button", className: "btn btn-secondary", textContent: "Close", onClick: () => close(null) }),
              saveBtn,
            ])
          );
          form.addEventListener("submit", async (e) => {
            e.preventDefault();
            clearBanner(errBox);
            saveBtn.disabled = true;
            try {
              await apiFetch(`/api/portals/${item.connection.id}/resume-state/confirm/`, {
                method: "POST",
                headers: { "Content-Type": "application/json" },
                body: JSON.stringify({
                  status: statusSel.value,
                  matched_library_resume_id: libSel.value || null,
                  detected_resume_name: nameInput.value.trim(),
                }),
              });
              close(true);
              showBanner(banner, `${item.name} portal resume state confirmed.`, "success");
            } catch (err) {
              showBanner(errBox, err.message, "error");
            } finally {
              saveBtn.disabled = false;
            }
          });
          body.appendChild(form);
        },
      });
    } catch (err) {
      showBanner(banner, err.message, "error");
    }
  }

  function openDetailsModal(item) {
    const conn = item.connection;
    openCustomModal({
      title: `${item.name} — Details & Resume Config`,
      renderBody: (body, close) => {
        const capRows = [
          ["Auth model", item.auth_method === "browser_session" ? "User-assisted browser session" : "External career site"],
          ["Official public API", item.capabilities.official_api ? "Available" : "None verified"],
          ["Encrypted session storage", item.capabilities.session_management ? "Supported (Phase 4)" : "No"],
          ["Job discovery connector", item.capabilities.job_discovery ? "Active" : "Deferred to Phase 7"],
          ["Direct apply connector", item.capabilities.direct_apply ? "Active" : "Deferred to Phase 10"],
          ["Human intervention", item.capabilities.requires_human_intervention ? "Required for login/OTP/CAPTCHA" : "Optional"],
        ];

        const table = el("table", { className: "data-table" }, [
          el("tbody", {}, capRows.map(([k, v]) => el("tr", {}, [el("th", { textContent: k }), el("td", { textContent: v })]))),
        ]);
        body.appendChild(el("div", { className: "table-wrap", style: "margin-bottom: 0.9rem;" }, [table]));
        body.appendChild(el("p", { className: "muted", textContent: item.notes }));

        if (!conn) {
          body.appendChild(
            el("div", { className: "hf-modal-actions" }, [
              el("button", { type: "button", className: "btn btn-secondary", textContent: "Close", onClick: () => close(null) }),
              el("button", {
                type: "button",
                className: "btn btn-primary",
                textContent: "Initiate Connection",
                onClick: async () => {
                  close(null);
                  await initiatePortal(item.portal);
                },
              }),
            ])
          );
          return;
        }

        const errorBox = el("div", { className: "banner banner--error hidden" });
        const form = el("form", { className: "stack-form", style: "margin-top: 1rem;" });

        const labelInput = el("input", { type: "text", name: "custom_label", maxLength: "120", value: conn.custom_label || "" });
        const urlInput = item.supports_custom_url
          ? el("input", { type: "url", name: "portal_url", placeholder: "https://careers.company.com", value: conn.portal_url || "" })
          : null;

        const modeSelect = el("select", { name: "resume_handling_mode" }, [
          el("option", { value: "use_portal_default", textContent: "Use portal profile default resume" }),
          el("option", { value: "prompt_before_replace", textContent: "Prompt before replacing portal resume" }),
          el("option", { value: "prefer_hireflow_resume", textContent: "Attach selected HireFlow resume when supported" }),
        ]);
        modeSelect.value = conn.resume_handling_mode || "use_portal_default";

        const resumeSelect = el("select", { name: "preferred_resume" }, [
          el("option", { value: "", textContent: "None selected" }),
          ...state.resumes.map((r) => el("option", { value: r.id, textContent: `${r.title} (${r.file_format.toUpperCase()})` })),
        ]);
        resumeSelect.value = conn.preferred_resume || "";

        form.appendChild(errorBox);
        form.appendChild(el("label", {}, ["Custom label (optional)", labelInput]));
        if (urlInput) form.appendChild(el("label", {}, ["Career page URL (HTTPS)", urlInput]));
        form.appendChild(el("label", {}, ["Portal resume handling", modeSelect]));
        form.appendChild(el("label", {}, ["Preferred HireFlow resume", resumeSelect]));

        const saveBtn = el("button", { type: "submit", className: "btn btn-primary", textContent: "Save Configuration" });
        form.appendChild(
          el("div", { className: "hf-modal-actions" }, [
            el("button", { type: "button", className: "btn btn-secondary", textContent: "Cancel", onClick: () => close(null) }),
            saveBtn,
          ])
        );

        form.addEventListener("submit", async (e) => {
          e.preventDefault();
          clearBanner(errorBox);
          saveBtn.disabled = true;
          const payload = {
            custom_label: labelInput.value.trim(),
            resume_handling_mode: modeSelect.value,
            preferred_resume: resumeSelect.value || null,
          };
          if (urlInput) payload.portal_url = urlInput.value.trim();

          try {
            await apiFetch(`/api/portals/${conn.id}/`, {
              method: "PATCH",
              headers: { "Content-Type": "application/json" },
              body: JSON.stringify(payload),
            });
            close(true);
            showBanner(banner, `${item.name} settings updated.`, "success");
            await loadData();
          } catch (err) {
            showBanner(errorBox, err.message, "error");
          } finally {
            saveBtn.disabled = false;
          }
        });

        body.appendChild(form);
      },
    });
  }

  function renderGrid() {
    gridEl.textContent = "";
    state.catalog.forEach((item) => {
      const conn = item.connection;
      const headerTop = el("div", { className: "resume-card-top" }, [
        el("div", {}, [
          el("div", { className: "resume-title", textContent: conn && conn.custom_label ? `${item.name} — ${conn.custom_label}` : item.name }),
          el("div", {
            className: "muted",
            textContent: item.integration_status === "assisted_session_ready" ? "User-assisted session setup" : "User-assisted placeholder",
          }),
        ]),
        el("span", { className: badgeClass(conn) }, [el("span", { className: "status-dot" }), statusLabel(conn)]),
      ]);

      const meta = el("div", { className: "portal-meta" }, [
        el("span", { textContent: conn && conn.status_message ? conn.status_message : item.notes }),
        conn ? el("span", { textContent: `Last checked: ${formatTime(conn.last_checked_at)}` }) : null,
        conn && conn.last_verified_at ? el("span", { textContent: `Last verified: ${formatTime(conn.last_verified_at)}` }) : null,
        conn && conn.preferred_resume_title ? el("span", { textContent: `Portal resume: ${conn.preferred_resume_title}` }) : null,
        conn && conn.portal_url ? el("span", { textContent: `URL: ${conn.portal_url}` }) : null,
      ]);

      const actions = el("div", { className: "resume-actions" });
      if (!conn) {
        actions.appendChild(
          el("button", {
            type: "button",
            className: "btn btn-primary btn-sm",
            textContent: "Initiate Connection",
            onClick: () => initiatePortal(item.portal),
          })
        );
      } else {
        actions.appendChild(
          el("button", {
            type: "button",
            className: "btn btn-secondary btn-sm",
            textContent: "Check Status",
            onClick: () => runPortalAction(conn.id, "check", "Connection checked."),
          })
        );
        actions.appendChild(
          el("button", {
            type: "button",
            className: "btn btn-secondary btn-sm",
            textContent: "Reconnect",
            onClick: () => runPortalAction(conn.id, "reconnect", "Reconnection initiated."),
          })
        );
        actions.appendChild(
          el("button", {
            type: "button",
            className: "btn btn-secondary btn-sm",
            textContent: "Portal Resume",
            onClick: () => openPortalResumeModal(item),
          })
        );
        if (conn.status !== "disconnected") {
          actions.appendChild(
            el("button", {
              type: "button",
              className: "btn btn-danger btn-sm",
              textContent: "Disconnect",
              onClick: () => disconnectPortal(item),
            })
          );
        }
      }
      actions.appendChild(
        el("button", {
          type: "button",
          className: "btn btn-secondary btn-sm",
          textContent: "Details",
          onClick: () => openDetailsModal(item),
        })
      );

      const card = el("article", { className: "portal-card" }, [headerTop, meta, actions]);
      gridEl.appendChild(card);
    });
  }

  async function loadData() {
    loadingEl.classList.remove("hidden");
    try {
      const [catalog, resumes] = await Promise.all([apiFetch("/api/portals/"), apiFetch("/api/resumes/")]);
      state.catalog = catalog;
      state.resumes = resumes;
      renderSummary();
      renderGrid();
    } catch (err) {
      showBanner(banner, err.message, "error");
    } finally {
      loadingEl.classList.add("hidden");
    }
  }

  refreshBtn.addEventListener("click", loadData);

  initSession()
    .then(async (user) => {
      if (!user) {
        authGate.classList.remove("hidden");
        return;
      }
      workspace.classList.remove("hidden");
      await loadData();
    })
    .catch((err) => showBanner(banner, err.message, "error"));
})();
