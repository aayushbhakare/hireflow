import json
import logging
from unittest.mock import patch

from django.conf import settings
from django.contrib.staticfiles import finders
from django.db import OperationalError
from django.test import TestCase

from config.celery import app as celery_app
from config.logging import JsonFormatter


class FoundationTests(TestCase):
    def test_home_page_renders_and_links_stylesheet(self):
        response = self.client.get("/")
        self.assertEqual(response.status_code, 200)
        self.assertContains(response, "HireFlow")
        self.assertContains(response, "/static/css/app.css")

    def test_phase4_frontend_pages_render_with_shared_navigation(self):
        pages = [
            ("/login/", "/static/js/auth.js"),
            ("/register/", "/static/js/auth.js"),
            ("/verify-email/", "/static/js/auth.js"),
            ("/reset-password/", "/static/js/auth.js"),
            ("/profile/", "/static/js/profile.js"),
            ("/resumes/", "/static/js/resumes.js"),
            ("/jobs/discover/", "/static/js/jobs_discover.js"),
            ("/jobs/batches/", "/static/js/jobs_batches.js"),
            ("/jobs/analyze/", "/static/js/job_analysis.js"),
            ("/preferences/", "/static/js/preferences.js"),
            ("/portals/", "/static/js/portals.js"),
            ("/ai/", "/static/js/ai.js"),
        ]
        for url, script in pages:
            res = self.client.get(url)
            self.assertEqual(res.status_code, 200, msg=f"Failed rendering {url}")
            self.assertContains(res, "/static/css/app.css")
            self.assertContains(res, "/static/js/app.js")
            self.assertContains(res, script)
            self.assertContains(res, 'href="/jobs/discover/"')
            self.assertContains(res, 'href="/jobs/analyze/"')
            self.assertContains(res, 'href="/preferences/"')
            self.assertContains(res, 'href="/portals/"')

    def test_static_css_file_exists(self):
        self.assertIsNotNone(finders.find("css/app.css"))

    def test_health_endpoint_checks_database(self):
        response = self.client.get("/api/health/")
        self.assertEqual(response.status_code, 200)
        self.assertEqual(response.json(), {"status": "ok", "database": "ok"})

    def test_health_endpoint_returns_503_on_database_error(self):
        with (
            self.assertLogs("config.urls", level="ERROR"),
            patch("config.urls.connection.cursor", side_effect=OperationalError("db down")),
        ):
            response = self.client.get("/api/health/")
        self.assertEqual(response.status_code, 503)
        self.assertEqual(response.json(), {"status": "error", "database": "unavailable"})

    def test_timezone_and_celery_settings_loaded(self):
        self.assertEqual(settings.TIME_ZONE, "Asia/Kolkata")
        self.assertTrue(settings.CELERY_BROKER_URL.startswith("redis://"))
        self.assertEqual(celery_app.conf.timezone, "Asia/Kolkata")

    def test_json_formatter_outputs_valid_json(self):
        formatter = JsonFormatter()
        record = logging.LogRecord("hireflow.test", logging.INFO, __file__, 1, "ready", (), None)
        parsed = json.loads(formatter.format(record))
        self.assertEqual(parsed["level"], "INFO")
        self.assertEqual(parsed["logger"], "hireflow.test")
        self.assertEqual(parsed["message"], "ready")
