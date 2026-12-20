"use strict";

(function () {
  const navToggleBtn = document.getElementById("nav-toggle-btn");
  const primaryNav = document.getElementById("primary-nav");
  if (navToggleBtn && primaryNav) {
    navToggleBtn.addEventListener("click", () => {
      const open = primaryNav.classList.toggle("is-open");
      navToggleBtn.setAttribute("aria-expanded", open ? "true" : "false");
    });
  }

  function getCookie(name) {
    const match = document.cookie.match(new RegExp("(?:^|; )" + name + "=([^;]*)"));
    return match ? decodeURIComponent(match[1]) : "";
  }

  async function ensureCsrfCookie() {
    if (!getCookie("csrftoken")) {
      await fetch("/api/auth/csrf/", { credentials: "same-origin" });
    }
    return getCookie("csrftoken");
  }

  function extractErrorMessage(payload) {
    if (!payload) return "Request failed.";
    if (typeof payload === "string") return payload;
    if (typeof payload.detail === "string") return payload.detail;
    const parts = [];
    for (const [key, val] of Object.entries(payload)) {
      const prefix = key === "non_field_errors" ? "" : `${key}: `;
      if (Array.isArray(val)) parts.push(`${prefix}${val.join(", ")}`);
      else if (typeof val === "string") parts.push(`${prefix}${val}`);
      else if (val && typeof val === "object") parts.push(`${prefix}${extractErrorMessage(val)}`);
    }
    return parts.join(" | ") || "Validation error.";
  }

  async function apiFetch(url, options = {}) {
    const method = (options.method || "GET").toUpperCase();
    const headers = new Headers(options.headers || {});
    if (!["GET", "HEAD", "OPTIONS"].includes(method)) {
      headers.set("X-CSRFToken", await ensureCsrfCookie());
    }
    const response = await fetch(url, { ...options, headers, credentials: "same-origin" });
    const contentType = response.headers.get("content-type") || "";
    const payload = contentType.includes("application/json") ? await response.json() : null;
    if (!response.ok) {
      const err = new Error(payload ? extractErrorMessage(payload) : `Request failed (${response.status})`);
      err.status = response.status;
      err.payload = payload;
      throw err;
    }
    return payload;
  }

  function showBanner(bannerEl, message, kind = "info") {
    if (!bannerEl) return;
    bannerEl.textContent = message;
    bannerEl.className = `banner banner--${kind}`;
  }

  function clearBanner(bannerEl) {
    if (!bannerEl) return;
    bannerEl.className = "banner hidden";
    bannerEl.textContent = "";
  }

  function el(tag, attrs = {}, children = []) {
    const node = document.createElement(tag);
    for (const [k, v] of Object.entries(attrs)) {
      if (v === null || v === undefined) continue;
      if (k === "className") node.className = v;
      else if (k === "textContent") node.textContent = v;
      else if (k === "dataset") Object.assign(node.dataset, v);
      else if (k.startsWith("on") && typeof v === "function") node.addEventListener(k.slice(2).toLowerCase(), v);
      else node.setAttribute(k, String(v));
    }
    for (const child of Array.isArray(children) ? children : [children]) {
      if (child === null || child === undefined) continue;
      node.appendChild(typeof child === "string" ? document.createTextNode(child) : child);
    }
    return node;
  }

  // Shared accessible dialog modal
  const modalBackdrop = document.getElementById("hf-modal");
  const modalTitle = document.getElementById("hf-modal-title");
  const modalBody = document.getElementById("hf-modal-body");
  const modalActions = document.getElementById("hf-modal-actions");
  const modalCloseBtn = document.getElementById("hf-modal-close");
  let activeModalResolve = null;

  function closeModal(result = null) {
    if (!modalBackdrop) return;
    modalBackdrop.classList.add("hidden");
    const dialogEl = modalBackdrop.querySelector(".hf-modal-dialog");
    if (dialogEl) dialogEl.classList.remove("is-wide");
    modalBody.textContent = "";
    modalActions.textContent = "";
    if (activeModalResolve) {
      const fn = activeModalResolve;
      activeModalResolve = null;
      fn(result);
    }
  }

  if (modalCloseBtn && modalBackdrop) {
    modalCloseBtn.addEventListener("click", () => closeModal(null));
    modalBackdrop.addEventListener("click", (e) => {
      if (e.target === modalBackdrop) closeModal(null);
    });
    document.addEventListener("keydown", (e) => {
      if (e.key === "Escape" && !modalBackdrop.classList.contains("hidden")) closeModal(null);
    });
  }

  function openCustomModal({ title, renderBody, actions = [] }) {
    return new Promise((resolve) => {
      if (activeModalResolve) closeModal(null);
      activeModalResolve = resolve;
      modalTitle.textContent = title;
      modalBody.textContent = "";
      modalActions.textContent = "";
      if (renderBody) renderBody(modalBody, closeModal);
      actions.forEach((act) => {
        const btn = el("button", {
          type: "button",
          className: `btn ${act.className || "btn-secondary"}`,
          textContent: act.label,
          onClick: () => closeModal(act.value),
        });
        modalActions.appendChild(btn);
      });
      modalBackdrop.classList.remove("hidden");
      const firstInput = modalBody.querySelector("input, select, textarea, button") || modalActions.querySelector("button");
      if (firstInput) firstInput.focus();
    });
  }

  function confirmModal({ title, message, confirmLabel = "Confirm", danger = false }) {
    return openCustomModal({
      title,
      renderBody: (body) => {
        body.appendChild(el("p", { className: "muted", textContent: message }));
      },
      actions: [
        { label: "Cancel", className: "btn-secondary", value: false },
        { label: confirmLabel, className: danger ? "btn-danger" : "btn-primary", value: true },
      ],
    }).then((val) => Boolean(val));
  }

  function promptModal({ title, label, initialValue = "", confirmLabel = "Save" }) {
    return new Promise((resolve) => {
      let inputEl = null;
      openCustomModal({
        title,
        renderBody: (body, close) => {
          const form = el("form", {
            className: "stack-form",
            onSubmit: (e) => {
              e.preventDefault();
              close(inputEl.value.trim());
            },
          });
          inputEl = el("input", { type: "text", value: initialValue, required: "required", maxlength: "160" });
          const field = el("label", {}, [label, inputEl]);
          const btnRow = el("div", { className: "hf-modal-actions" }, [
            el("button", { type: "button", className: "btn btn-secondary", textContent: "Cancel", onClick: () => close(null) }),
            el("button", { type: "submit", className: "btn btn-primary", textContent: confirmLabel }),
          ]);
          form.appendChild(field);
          form.appendChild(btnRow);
          body.appendChild(form);
        },
      }).then((val) => resolve(val));
    });
  }

  function mountTagInput(containerEl, { placeholder = "Type and press Add", maxItems = 30 } = {}) {
    let values = [];
    const input = el("input", { type: "text", placeholder });
    const addBtn = el("button", { type: "button", className: "btn btn-secondary btn-sm", textContent: "Add" });
    const chipList = el("div", { className: "chip-list" });

    function render() {
      chipList.textContent = "";
      values.forEach((val, idx) => {
        const chip = el("span", { className: "chip" }, [
          el("span", { textContent: val }),
          el("button", {
            type: "button",
            className: "chip-remove",
            "aria-label": `Remove ${val}`,
            textContent: "×",
            onClick: () => {
              values.splice(idx, 1);
              render();
            },
          }),
        ]);
        chipList.appendChild(chip);
      });
    }

    function addValue() {
      const cleaned = input.value.replace(/\s+/g, " ").trim();
      if (!cleaned) return;
      if (values.length >= maxItems) return;
      if (!values.some((v) => v.toLowerCase() === cleaned.toLowerCase())) {
        values.push(cleaned);
        render();
      }
      input.value = "";
      input.focus();
    }

    addBtn.addEventListener("click", addValue);
    input.addEventListener("keydown", (e) => {
      if (e.key === "Enter") {
        e.preventDefault();
        addValue();
      }
    });

    const wrap = el("div", { className: "tag-input-wrap" }, [
      el("div", { className: "tag-input-row" }, [input, addBtn]),
      chipList,
    ]);
    containerEl.appendChild(wrap);

    return {
      getValues: () => [...values],
      setValues: (next) => {
        values = Array.isArray(next) ? [...next] : [];
        render();
      },
    };
  }

  function updateHeaderSession(user) {
    const emailEl = document.getElementById("nav-user-email");
    const logoutBtn = document.getElementById("nav-logout-btn");
    const loginLink = document.getElementById("nav-login-link");
    const registerLink = document.getElementById("nav-register-link");
    if (!emailEl || !logoutBtn || !loginLink || !registerLink) return;

    if (user) {
      emailEl.textContent = user.email;
      emailEl.classList.remove("hidden");
      logoutBtn.classList.remove("hidden");
      loginLink.classList.add("hidden");
      registerLink.classList.add("hidden");
      logoutBtn.onclick = async () => {
        await apiFetch("/api/auth/logout/", { method: "POST" });
        window.location.href = "/login/";
      };
    } else {
      emailEl.textContent = "";
      emailEl.classList.add("hidden");
      logoutBtn.classList.add("hidden");
      loginLink.classList.remove("hidden");
      registerLink.classList.remove("hidden");
    }
  }

  async function initSession() {
    try {
      const me = await apiFetch("/api/auth/me/");
      updateHeaderSession(me);
      return me;
    } catch (err) {
      if (err.status === 401 || err.status === 403) {
        updateHeaderSession(null);
        return null;
      }
      throw err;
    }
  }

  function safeExternalUrl(url) {
    if (typeof url !== "string") return null;
    const cleaned = url.trim();
    if (!cleaned || /[\x00-\x1f\x7f]/.test(cleaned)) return null;
    try {
      const parsed = new URL(cleaned);
      if (parsed.protocol !== "https:" || parsed.username || parsed.password) return null;
      return parsed.toString();
    } catch (_err) {
      return null;
    }
  }

  window.HireFlow = {
    apiFetch,
    showBanner,
    clearBanner,
    el,
    safeExternalUrl,
    openCustomModal,
    closeModal,
    confirmModal,
    promptModal,
    mountTagInput,
    updateHeaderSession,
    initSession,
  };
})();
