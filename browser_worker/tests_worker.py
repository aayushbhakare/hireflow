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
from handlers import execute_connector_flow  # noqa: E402
from runner import _is_public_https_url, run_payload  # noqa: E402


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

                browser.close()
        finally:
            if os.path.exists(resume_path):
                os.unlink(resume_path)


if __name__ == "__main__":
    unittest.main()
