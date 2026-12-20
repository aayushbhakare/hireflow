"""Real Chromium tests for browser_worker/handlers.py and runner.py security guards.

Run with browser_worker/.venv/bin/python browser_worker/tests_worker.py.
Uses in-memory HTML pages (page.set_content) so no external site is contacted.
"""

import os
import sys
import tempfile
import unittest

from playwright.sync_api import sync_playwright

sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))
from handlers import _is_allowed_page_url, execute_connector_flow  # noqa: E402
from runner import _domain_matches, _is_public_https_url, _safe_route_data_url, run_payload  # noqa: E402


BASE_BUNDLE = {
    "mode": "submit",
    "connector": "greenhouse",
    "fields": {
        "first_name": {"field_label": "First Name", "value": "Aayush", "is_sensitive": False, "is_approved": True},
        "last_name": {"field_label": "Last Name", "value": "Engineer", "is_sensitive": False, "is_approved": True},
        "email": {"field_label": "Contact Email", "value": "aayush.verified@example.com", "is_sensitive": False, "is_approved": True},
        "phone": {"field_label": "Phone", "value": "+919999990001", "is_sensitive": False, "is_approved": True},
        "work_authorization": {"field_label": "Work Authorization", "value": "Authorized", "is_sensitive": True, "is_approved": True},
    },
    "answers": [
        {
            "question_key": "q_backend",
            "question_text": "Describe your Python Django API work",
            "answer": "Built scalable Django REST services backed by PostgreSQL.",
            "is_sensitive": False,
            "is_approved": True,
        }
    ],
}


class BrowserWorkerPlaywrightTests(unittest.TestCase):
    def test_runner_blocks_non_public_and_non_https_urls(self):
        for bad_url in (
            "http://boards.greenhouse.io/acme/jobs/1",
            "https://localhost/apply",
            "https://127.0.0.1/apply",
            "https://169.254.169.254/latest/meta-data/",
            "https://10.0.0.5/internal",
            "file:///etc/passwd",
        ):
            self.assertFalse(_is_public_https_url(bad_url), bad_url)
            res = run_payload({"target_url": bad_url})
            self.assertFalse(res["submit_clicked"])
            self.assertEqual(res["error_category"], "destination_mismatch")

        self.assertTrue(_is_public_https_url("https://boards.greenhouse.io/acme/jobs/123"))

    def test_single_and_multistep_form_filling_upload_and_confirmation(self):
        with tempfile.NamedTemporaryFile(suffix=".pdf", delete=False) as tf:
            tf.write(b"%PDF-1.4 sample test resume content")
            resume_path = tf.name

        try:
            with sync_playwright() as pw:
                browser = pw.chromium.launch(headless=True)
                page = browser.new_page()

                # 1. Multi-step form: Step 1 -> Next -> Step 2 (upload + select + textarea) -> Submit -> Confirmation DOM
                page.set_content(
                    """
                    <form id="application_form">
                      <div id="step1">
                        <label for="fn">First Name *</label><input id="fn" type="text" required>
                        <label for="ln">Last Name *</label><input id="ln" type="text" required>
                        <label for="em">Email *</label><input id="em" type="email" required>
                        <button type="button" id="next-btn" onclick="document.getElementById('step1').style.display='none'; document.getElementById('next-btn').style.display='none'; document.getElementById('step2').style.display='block';">Next</button>
                      </div>
                      <div id="step2" style="display:none;">
                        <label for="cv">Resume *</label><input id="cv" type="file" required>
                        <label for="auth">Are you authorized to work?</label>
                        <select id="auth"><option value="">Select</option><option value="Authorized">Authorized</option></select>
                        <label for="q1">Describe your Python Django API work</label><textarea id="q1"></textarea>
                        <button type="button" id="submit-btn" onclick="document.getElementById('application_form').innerHTML='<div id=application_confirmation>Thank you for applying! Confirmation ID: GH-90421</div>';">Submit Application</button>
                      </div>
                    </form>
                    """
                )
                payload = {**BASE_BUNDLE, "resume_file_path": resume_path}
                out = execute_connector_flow(page, payload, response_status=200)
                self.assertTrue(out["submit_clicked"])
                self.assertTrue(any("Thank you for applying" in s for s in out.get("confirmation_signals", [])))
                self.assertIn("GH-90421", out.get("page_text_excerpt", ""))

                # 2. CAPTCHA detection MUST pause cleanly without touching Submit
                page.set_content(
                    """
                    <form id="application_form">
                      <label for="fn">First Name *</label><input id="fn" type="text" required>
                      <div class="g-recaptcha" data-sitekey="abc">Please verify you are human</div>
                      <button type="submit">Submit Application</button>
                    </form>
                    """
                )
                gate_out = execute_connector_flow(page, payload, response_status=200)
                self.assertFalse(gate_out["submit_clicked"])
                self.assertEqual(gate_out["security_gate"], "captcha_required")

                # 3. Missing mandatory unmapped field MUST stop BEFORE Submit
                page.set_content(
                    """
                    <form id="application_form">
                      <label for="fn">First Name *</label><input id="fn" type="text" required>
                      <label for="secret_clearance">Security Clearance Number *</label><input id="secret_clearance" type="text" required>
                      <button type="submit">Submit Application</button>
                    </form>
                    """
                )
                miss_out = execute_connector_flow(page, payload, response_status=200)
                self.assertFalse(miss_out["submit_clicked"])
                self.assertEqual(miss_out["error_category"], "missing_mandatory_field")
                self.assertTrue(any("Security Clearance" in f for f in miss_out["missing_fields"]))

                # 4. Sensitive unapproved checkbox MUST NOT be auto-checked or submitted
                unapproved_payload = {
                    **payload,
                    "fields": {k: v for k, v in payload["fields"].items() if not v.get("is_sensitive")},
                }
                page.set_content(
                    """
                    <form id="application_form">
                      <label for="fn">First Name *</label><input id="fn" type="text" required>
                      <label for="visa">Do you require visa sponsorship? *</label><input id="visa" type="checkbox" required>
                      <button type="submit">Submit Application</button>
                    </form>
                    """
                )
                sens_out = execute_connector_flow(page, unapproved_payload, response_status=200)
                self.assertFalse(sens_out["submit_clicked"])
                self.assertEqual(sens_out["error_category"], "missing_mandatory_field")

                # 5. Approved consent checkbox ("Consent granted") checks cleanly and captures post-submit 500 via route
                consent_payload = {
                    **payload,
                    "fields": {
                        **payload["fields"],
                        "background_check_consent": {
                            "field_label": "Background Check Consent",
                            "value": "Consent granted",
                            "is_sensitive": True,
                            "is_approved": True,
                        },
                    },
                }

                def _mock_post_500(route):
                    req = route.request
                    if req.url == "https://boards.greenhouse.io/acme/jobs/1/apply" and req.method == "GET":
                        route.fulfill(
                            status=200,
                            content_type="text/html",
                            body="""
                            <form id="application_form" method="POST" action="https://boards.greenhouse.io/acme/jobs/1/submit">
                              <label for="fn">First Name *</label><input id="fn" type="text" required>
                              <label for="bg">I consent to background check screening *</label><input id="bg" type="checkbox" required>
                              <button type="submit">Submit Application</button>
                            </form>
                            """,
                        )
                    elif req.url == "https://boards.greenhouse.io/acme/jobs/1/submit":
                        route.fulfill(
                            status=500,
                            content_type="text/html",
                            body="<h1>Internal Server Error</h1><p>Could not render confirmation.</p>",
                        )
                    else:
                        route.abort("blockedbyclient")

                ctx = browser.new_context()
                route_page = ctx.new_page()
                route_page.route("**/*", _mock_post_500)
                route_page.goto("https://boards.greenhouse.io/acme/jobs/1/apply", wait_until="domcontentloaded")
                post_500_out = execute_connector_flow(route_page, consent_payload, response_status=200)
                self.assertTrue(post_500_out["submit_clicked"])
                self.assertEqual(post_500_out["http_status"], 500)
                self.assertEqual(post_500_out["execution_stage"], "post_submit")

                # 6. Pre-submit 422 validation failure captured post-submit cleanly via synthetic fetch/navigation
                def _mock_post_422(route):
                    req = route.request
                    if req.url == "https://boards.greenhouse.io/acme/jobs/2/apply" and req.method == "GET":
                        route.fulfill(
                            status=200,
                            content_type="text/html",
                            body="""
                            <form id="application_form" method="POST" action="https://boards.greenhouse.io/acme/jobs/2/submit">
                              <label for="fn">First Name *</label><input id="fn" type="text" required>
                              <button type="submit">Submit Application</button>
                            </form>
                            """,
                        )
                    elif req.url == "https://boards.greenhouse.io/acme/jobs/2/submit":
                        route.fulfill(
                            status=422,
                            content_type="text/html",
                            body="<div class='error-message'>Please fix errors: Email is required.</div>",
                        )
                    else:
                        route.abort("blockedbyclient")

                route_page2 = ctx.new_page()
                route_page2.route("**/*", _mock_post_422)
                route_page2.goto("https://boards.greenhouse.io/acme/jobs/2/apply", wait_until="domcontentloaded")
                post_422_out = execute_connector_flow(route_page2, payload, response_status=200)
                self.assertTrue(post_422_out["submit_clicked"])
                self.assertEqual(post_422_out["http_status"], 422)
                self.assertTrue(any("Please fix errors" in s for s in post_422_out.get("error_signals", [])))

                # 7. Verify stage_file persistence marks submit_initiated cleanly in temp stage JSON
                with tempfile.NamedTemporaryFile(suffix=".json", delete=False) as sf:
                    stage_file_path = sf.name
                try:
                    page.set_content(
                        """
                        <form id="application_form">
                          <label for="fn">First Name *</label><input id="fn" type="text" required>
                          <button type="button" onclick="document.getElementById('application_form').innerHTML='<div id=application_confirmation>Thank you for applying!</div>';">Submit Application</button>
                        </form>
                        """
                    )
                    staged_payload = {**payload, "stage_file": stage_file_path}
                    staged_out = execute_connector_flow(page, staged_payload, response_status=200)
                    self.assertTrue(staged_out["submit_clicked"])
                    with open(stage_file_path, "r", encoding="utf-8") as fh:
                        stage_txt = fh.read()
                    self.assertIn('"submit_clicked": true', stage_txt)
                    self.assertIn("post_submit_completed", stage_txt)
                finally:
                    if os.path.exists(stage_file_path):
                        os.unlink(stage_file_path)
                ctx.close()

                browser.close()
        finally:
            if os.path.exists(resume_path):
                os.unlink(resume_path)

    def test_non_canonical_ip_blocks_cookie_path_normalization_and_origin_check(self):
        for bad_url in (
            "https://0x7f000001/apply",
            "https://2130706433/apply",
            "https://[::ffff:127.0.0.1]/apply",
            "https://[::ffff:169.254.169.254]/latest",
        ):
            self.assertFalse(_is_public_https_url(bad_url), bad_url)

        self.assertTrue(_domain_matches(".greenhouse.io", ["greenhouse.io"]))
        self.assertFalse(_domain_matches(".evil.com", ["greenhouse.io"]))

        self.assertTrue(_safe_route_data_url("about:blank"))
        self.assertTrue(_safe_route_data_url("data:image/png;base64,AAA="))
        self.assertFalse(_safe_route_data_url("data:text/html,<script>alert(1)</script>"))

        payload = {"target_url": "https://boards.greenhouse.io/acme/jobs/1", "allowed_target_domains": ["greenhouse.io"]}
        self.assertTrue(_is_allowed_page_url("https://boards.greenhouse.io/acme/jobs/1", payload))
        self.assertFalse(_is_allowed_page_url("https://evil.example/phish", payload))


if __name__ == "__main__":
    unittest.main()
