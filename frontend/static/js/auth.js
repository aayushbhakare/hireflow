"use strict";

(function () {
  const { apiFetch, showBanner, clearBanner, initSession } = window.HireFlow;
  const banner = document.getElementById("status-banner");
  const params = new URLSearchParams(window.location.search);

  function safeNextUrl() {
    const next = (params.get("next") || "").trim();
    if (next.startsWith("/") && !next.startsWith("//") && !next.startsWith("/\\")) return next;
    return "/";
  }

  initSession().then((user) => {
    if (user && document.getElementById("login-form")) {
      window.location.href = safeNextUrl();
    }
  });

  const loginForm = document.getElementById("login-form");
  if (loginForm) {
    loginForm.addEventListener("submit", async (e) => {
      e.preventDefault();
      clearBanner(banner);
      const btn = loginForm.querySelector('button[type="submit"]');
      btn.disabled = true;
      try {
        await apiFetch("/api/auth/login/", {
          method: "POST",
          headers: { "Content-Type": "application/json" },
          body: JSON.stringify({
            email: loginForm.email.value,
            password: loginForm.password.value,
          }),
        });
        window.location.href = safeNextUrl();
      } catch (err) {
        showBanner(banner, err.message, "error");
        if (err.status === 403 && err.message.toLowerCase().includes("not verified")) {
          const emailParam = encodeURIComponent(loginForm.email.value.trim());
          const verifyHint = document.getElementById("unverified-link");
          if (verifyHint) {
            verifyHint.href = `/verify-email/?email=${emailParam}`;
            verifyHint.classList.remove("hidden");
          }
        }
      } finally {
        btn.disabled = false;
      }
    });
  }

  const registerForm = document.getElementById("register-form");
  if (registerForm) {
    registerForm.addEventListener("submit", async (e) => {
      e.preventDefault();
      clearBanner(banner);
      const btn = registerForm.querySelector('button[type="submit"]');
      btn.disabled = true;
      const emailVal = registerForm.email.value.trim();
      try {
        const data = await apiFetch("/api/auth/register/", {
          method: "POST",
          headers: { "Content-Type": "application/json" },
          body: JSON.stringify({
            email: emailVal,
            password: registerForm.password.value,
          }),
        });
        showBanner(banner, data.detail || "Account created. Verify your email with the 6-digit code.", "success");
        setTimeout(() => {
          window.location.href = `/verify-email/?email=${encodeURIComponent(emailVal)}`;
        }, 600);
      } catch (err) {
        showBanner(banner, err.message, "error");
      } finally {
        btn.disabled = false;
      }
    });
  }

  const verifyForm = document.getElementById("verify-form");
  if (verifyForm) {
    const emailParam = params.get("email");
    if (emailParam) verifyForm.email.value = emailParam;

    verifyForm.addEventListener("submit", async (e) => {
      e.preventDefault();
      clearBanner(banner);
      const btn = verifyForm.querySelector('button[type="submit"]');
      btn.disabled = true;
      try {
        const data = await apiFetch("/api/auth/verify-email/", {
          method: "POST",
          headers: { "Content-Type": "application/json" },
          body: JSON.stringify({
            email: verifyForm.email.value,
            otp: verifyForm.otp.value,
          }),
        });
        showBanner(banner, data.detail || "Email verified. You can sign in now.", "success");
        setTimeout(() => {
          window.location.href = "/login/";
        }, 700);
      } catch (err) {
        showBanner(banner, err.message, "error");
      } finally {
        btn.disabled = false;
      }
    });

    const resendBtn = document.getElementById("resend-otp-btn");
    if (resendBtn) {
      resendBtn.addEventListener("click", async () => {
        clearBanner(banner);
        const email = verifyForm.email.value.trim();
        if (!email) {
          showBanner(banner, "Enter your account email before requesting a new code.", "error");
          return;
        }
        resendBtn.disabled = true;
        try {
          const data = await apiFetch("/api/auth/resend-verification/", {
            method: "POST",
            headers: { "Content-Type": "application/json" },
            body: JSON.stringify({ email }),
          });
          showBanner(banner, data.detail, "info");
        } catch (err) {
          showBanner(banner, err.message, "error");
        } finally {
          resendBtn.disabled = false;
        }
      });
    }
  }

  const resetRequestForm = document.getElementById("reset-request-form");
  const resetConfirmForm = document.getElementById("reset-confirm-form");
  if (resetRequestForm && resetConfirmForm) {
    resetRequestForm.addEventListener("submit", async (e) => {
      e.preventDefault();
      clearBanner(banner);
      const btn = resetRequestForm.querySelector('button[type="submit"]');
      btn.disabled = true;
      const email = resetRequestForm.email.value.trim();
      try {
        const data = await apiFetch("/api/auth/password-reset/request/", {
          method: "POST",
          headers: { "Content-Type": "application/json" },
          body: JSON.stringify({ email }),
        });
        resetConfirmForm.email.value = email;
        showBanner(banner, data.detail, "info");
      } catch (err) {
        showBanner(banner, err.message, "error");
      } finally {
        btn.disabled = false;
      }
    });

    resetConfirmForm.addEventListener("submit", async (e) => {
      e.preventDefault();
      clearBanner(banner);
      const btn = resetConfirmForm.querySelector('button[type="submit"]');
      btn.disabled = true;
      try {
        const data = await apiFetch("/api/auth/password-reset/confirm/", {
          method: "POST",
          headers: { "Content-Type": "application/json" },
          body: JSON.stringify({
            email: resetConfirmForm.email.value,
            otp: resetConfirmForm.otp.value,
            new_password: resetConfirmForm.new_password.value,
          }),
        });
        showBanner(banner, data.detail, "success");
        setTimeout(() => {
          window.location.href = "/login/";
        }, 700);
      } catch (err) {
        showBanner(banner, err.message, "error");
      } finally {
        btn.disabled = false;
      }
    });
  }
})();
