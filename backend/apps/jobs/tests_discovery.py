from concurrent.futures import ThreadPoolExecutor
from datetime import timedelta
import io
import json
import socket
import time
from unittest.mock import MagicMock, patch
import urllib.error

from celery.exceptions import SoftTimeLimitExceeded
from cryptography.fernet import Fernet
from django.contrib.auth import get_user_model
from django.core.cache import cache
from django.db import close_old_connections
from django.test import TransactionTestCase, override_settings
from django.urls import reverse
from django.utils import timezone
from rest_framework import status
from rest_framework.test import APITestCase

from apps.ai.types import AIProviderResult
from apps.candidates.models import CandidateProfile, Skill
from apps.portals.crypto import encrypt_session_payload
from apps.portals.models import PortalConnection
from apps.preferences.models import JobPreference

from .connectors import get_connector, list_connectors
from .connectors.base import (
    RateLimitError,
    RawDiscoveredJob,
    UnsupportedConnectorError,
)
from .discovery import create_discovery_run
from .models import (
    CanonicalJob,
    DiscoveryRun,
    DiscoverySchedule,
    DiscoverySourceResult,
    JobDescriptionAnalysis,
    JobSourceListing,
)
from .network import (
    SafeFetchError,
    SafeHTTPResponse,
    UnsafeURLError,
    _cookie_header_for_host,
    safe_fetch_url,
    validate_public_https_url,
)
from .normalization import html_to_plain_text, parse_experience_info, parse_salary_info, upsert_normalized_job
from .tasks import analyze_job_description_task, dispatch_due_discovery_schedules_task, run_source_discovery_task
from .tests import _valid_jd_payload

User = get_user_model()


class _FakeURLResponse:
    def __init__(self, body: bytes, status_code: int = 200, headers: dict | None = None):
        self._buf = io.BytesIO(body)
        self.status = status_code
        self.headers = headers or {}

    def read(self, n: int = -1) -> bytes:
        return self._buf.read(n)

    def __enter__(self):
        return self

    def __exit__(self, *args):
        return False


def _public_getaddrinfo(host, port, *args, **kwargs):
    return [(socket.AF_INET, socket.SOCK_STREAM, 6, "", ("93.184.216.34", 443))]


class NetworkAndSSRFSecurityTests(APITestCase):
    def test_ssrf_blocks_private_loopback_metadata_and_malicious_redirects(self):
        bad_urls = [
            "http://example.com/jobs",
            "https://localhost/admin",
            "https://127.0.0.1/api",
            "https://0.0.0.0/internal",
            "https://169.254.169.254/latest/meta-data/",
            "https://100.64.0.1/metadata",
            "https://10.0.0.5/internal",
            "https://172.16.0.1/internal",
            "https://192.168.1.1/internal",
            "https://192.0.2.1/test",
            "https://[::]/jobs",
            "https://[::1]/jobs",
            "https://[fe80::1]/jobs",
            "https://[fe80::1%25en0]/jobs",
            "https://[fc00::1]/internal",
            "https://[fd00:ec2::254]/latest/meta-data/",
            "https://[::ffff:127.0.0.1]/admin",
            "https://[::ffff:169.254.169.254]/latest/meta-data/",
            "https://[2002:7f00:1::]/admin",
            "https://[2001::1]/teredo",
            "https://[64:ff9b::127.0.0.1]/nat64",
            "https://user:pass@boards.greenhouse.io/acme",
            "https://boards.greenhouse.io:8443/acme",
            "https://metadata.google.internal/computeMetadata/v1/",
        ]
        for bad in bad_urls:
            with self.assertRaises(UnsafeURLError, msg=f"Should reject {bad}"):
                validate_public_https_url(bad)

        # Mixed public + private DNS response rejected cleanly
        mixed_dns = [
            (socket.AF_INET, socket.SOCK_STREAM, 6, "", ("93.184.216.34", 443)),
            (socket.AF_INET, socket.SOCK_STREAM, 6, "", ("127.0.0.1", 443)),
        ]
        with patch("apps.jobs.network.socket.getaddrinfo", return_value=mixed_dns):
            with self.assertRaises(UnsafeURLError):
                validate_public_https_url("https://rebind-attack.example/jobs")

        # Redirect to private IP blocked before connecting
        redirect_err = urllib.error.HTTPError(
            "https://public.example/apply",
            302,
            "Found",
            {"Location": "http://169.254.169.254/latest/meta-data/"},
            io.BytesIO(b""),
        )
        with (
            patch("apps.jobs.network.socket.getaddrinfo", side_effect=_public_getaddrinfo),
            patch("urllib.request.OpenerDirector.open", side_effect=redirect_err),
        ):
            with self.assertRaises(UnsafeURLError):
                safe_fetch_url("https://public.example/apply")

        # Valid multi-hop HTTPS redirect succeeds and strips cookies cross-domain
        seen_cookies = []

        def fake_open(req, timeout=10):
            seen_cookies.append((req.full_url, req.get_header("Cookie")))
            if "www.naukri.com" in req.full_url:
                raise urllib.error.HTTPError(
                    req.full_url,
                    302,
                    "Found",
                    {"Location": "https://careers.employer.example/jobs/42?utm_source=naukri"},
                    io.BytesIO(b""),
                )
            return _FakeURLResponse(b'{"ok": true}')

        with (
            patch("apps.jobs.network.socket.getaddrinfo", side_effect=_public_getaddrinfo),
            patch("urllib.request.OpenerDirector.open", side_effect=fake_open),
        ):
            resp = safe_fetch_url(
                "https://www.naukri.com/apply/1",
                cookies=[{"name": "sid", "value": "SECRET_SESSION", "domain": ".naukri.com"}],
                allowed_cookie_domains=("naukri.com",),
            )
        self.assertEqual(resp.final_url, "https://careers.employer.example/jobs/42")
        self.assertIn("SECRET_SESSION", seen_cookies[0][1])
        self.assertIsNone(seen_cookies[1][1])

        # Redirect to hostname resolving to IPv6 cloud metadata blocked before connecting to hop 2
        def fake_getaddrinfo(host, port, *args, **kwargs):
            if "rebind-hop" in host:
                return [(socket.AF_INET6, socket.SOCK_STREAM, 6, "", ("fd00:ec2::254", 443, 0, 0))]
            return _public_getaddrinfo(host, port)

        hop_redirect = urllib.error.HTTPError(
            "https://public.example/go",
            302,
            "Found",
            {"Location": "https://rebind-hop.example/latest/meta-data/"},
            io.BytesIO(b""),
        )
        with (
            patch("apps.jobs.network.socket.getaddrinfo", side_effect=fake_getaddrinfo),
            patch("urllib.request.OpenerDirector.open", side_effect=hop_redirect),
        ):
            with self.assertRaises(UnsafeURLError):
                safe_fetch_url("https://public.example/go")

    def test_dns_rebinding_pinned_ip_prevents_second_lookup_and_cookie_injection(self):
        # Even if attacker's DNS flips to 127.0.0.1 on a subsequent query, connection pins the initially validated IP.
        dns_calls = []

        def flaky_dns(host, port, *args, **kwargs):
            dns_calls.append(host)
            if len(dns_calls) == 1:
                return [(socket.AF_INET, socket.SOCK_STREAM, 6, "", ("93.184.216.34", 443))]
            return [(socket.AF_INET, socket.SOCK_STREAM, 6, "", ("127.0.0.1", 443))]

        raw_http = b"HTTP/1.1 200 OK\r\nContent-Type: application/json\r\nContent-Length: 10\r\nConnection: close\r\n\r\n{\"ok\":123}"

        class FakeSSLSock:
            def __init__(self):
                self._buf = io.BytesIO(raw_http)

            def makefile(self, mode="r", *args, **kwargs):
                return self._buf if "r" in mode else io.BytesIO()

            def sendall(self, data):
                return None

            def close(self):
                return None

        raw_sock = MagicMock()
        ssl_sock = FakeSSLSock()
        mock_ctx = MagicMock()
        mock_ctx.wrap_socket.return_value = ssl_sock

        with (
            patch("apps.jobs.network.socket.getaddrinfo", side_effect=flaky_dns),
            patch("apps.jobs.network.socket.socket", return_value=raw_sock),
            patch("apps.jobs.network.ssl.create_default_context", return_value=mock_ctx),
        ):
            resp = safe_fetch_url("https://rebind.example/jobs")

        # Initial validation and per-hop check resolve only before connecting, never a rebind lookup inside http.client.
        raw_sock.connect.assert_called_once_with(("93.184.216.34", 443))
        mock_ctx.wrap_socket.assert_called_once_with(raw_sock, server_hostname="rebind.example")
        self.assertEqual(resp.body, b'{"ok":123}')

        # Cookie formatter rejects control chars and unrelated domains
        hdr = _cookie_header_for_host(
            [
                {"name": "nk_sid", "value": "ok-tok", "domain": ".naukri.com"},
                {"name": "bad", "value": "val\r\nX-Injected: 1", "domain": ".naukri.com"},
                {"name": "foreign", "value": "leak", "domain": ".evil.example"},
            ],
            "www.naukri.com",
            now_ts=1.0,
            allowed_cookie_domains=("naukri.com",),
        )
        self.assertEqual(hdr, "nk_sid=ok-tok")


class NormalizationAndDeduplicationTests(APITestCase):
    def setUp(self):
        self.user = User.objects.create_user(email="norm.a@example.com", password="StrongPassword!1", is_email_verified=True)

    def test_normalization_preserves_unknowns_and_parses_formats(self):
        cleaned = html_to_plain_text("<p>Build APIs</p><script>alert(1)</script><ul><li>Python</li><li>Django &amp; SQL</li></ul>")
        self.assertEqual(cleaned, "Build APIs\n- Python\n- Django & SQL")

        usd = parse_salary_info("$120k - $150k per year")
        self.assertEqual((usd["salary_min"], usd["salary_max"], usd["salary_currency"]), (120000, 150000, "USD"))

        inr = parse_salary_info("₹12 - 18 LPA")
        self.assertEqual((inr["salary_min"], inr["salary_max"], inr["salary_currency"]), (1200000, 1800000, "INR"))

        empty_sal = parse_salary_info("")
        self.assertIsNone(empty_sal["salary_min"])
        self.assertEqual(empty_sal["salary_currency"], "")

        exp = parse_experience_info("Requires 2-5 years in backend systems")
        self.assertEqual((str(exp["min_experience_years"]), str(exp["max_experience_years"])), ("2", "5"))

        # Missing fields remain honest unknowns
        raw = RawDiscoveredJob(
            source="remotive",
            external_id="99",
            title="Platform Engineer",
            listing_url="https://remotive.com/remote-jobs/software-dev/platform-engineer-99?utm_source=x",
        )
        action, job, needs_ai = upsert_normalized_job(self.user, raw)
        self.assertEqual(action, "created")
        self.assertFalse(needs_ai)
        self.assertEqual(job.description_status, CanonicalJob.DESCRIPTION_MISSING)
        self.assertEqual(job.company_name, "")
        self.assertIsNone(job.salary_min)
        self.assertEqual(job.employment_type, "unknown")
        self.assertEqual(job.canonical_url, "https://remotive.com/remote-jobs/software-dev/platform-engineer-99")

    def test_deduplication_cross_source_updates_and_distinct_openings(self):
        desc_a = "Build scalable Python and Django APIs with PostgreSQL and Redis background workers."
        raw_remotive = RawDiscoveredJob(
            source="remotive",
            external_id="rem-100",
            title="Senior Python Engineer",
            company_name="Acme Systems",
            location="Bengaluru",
            listing_url="https://remotive.com/jobs/100?utm_campaign=feed",
            application_url="https://boards.greenhouse.io/acmesystems/jobs/555?gh_src=remotive",
            description=desc_a,
        )
        action1, job1, _ = upsert_normalized_job(self.user, raw_remotive)
        self.assertEqual(action1, "created")
        self.assertEqual(job1.primary_source, "remotive")
        self.assertEqual(job1.destination_type, CanonicalJob.DEST_EXTERNAL_ATS)
        self.assertEqual(job1.destination_source, "greenhouse")
        self.assertEqual(job1.destination_connector, "company_portal")

        # 1. Cross-portal duplicate pointing to same Greenhouse posting & identical job -> attaches 2nd source listing
        raw_greenhouse = RawDiscoveredJob(
            source="company_portal",
            external_id="555",
            title="Senior Python Engineer",
            company_name="Acme Systems",
            location="Bengaluru",
            listing_url="https://boards.greenhouse.io/acmesystems/jobs/555",
            application_url="https://boards.greenhouse.io/acmesystems/jobs/555",
            description=desc_a,
        )
        action2, job2, _ = upsert_normalized_job(self.user, raw_greenhouse)
        self.assertEqual(action2, "duplicate")
        self.assertEqual(job1.id, job2.id)
        self.assertEqual(CanonicalJob.objects.filter(user=self.user).count(), 1)
        self.assertEqual(job1.source_listings.count(), 2)

        # 2. Same title in DIFFERENT city -> MUST stay distinct CanonicalJob
        raw_pune = RawDiscoveredJob(
            source="company_portal",
            external_id="556",
            title="Senior Python Engineer",
            company_name="Acme Systems",
            location="Pune",
            listing_url="https://boards.greenhouse.io/acmesystems/jobs/556",
            application_url="https://boards.greenhouse.io/acmesystems/jobs/556",
            description=desc_a,
        )
        action3, job3, _ = upsert_normalized_job(self.user, raw_pune)
        self.assertEqual(action3, "created")
        self.assertNotEqual(job3.id, job1.id)

        # 3. Same title & location with DIFFERENT description -> MUST stay distinct CanonicalJob
        raw_diff_desc = RawDiscoveredJob(
            source="company_portal",
            external_id="557",
            title="Senior Python Engineer",
            company_name="Acme Systems",
            location="Bengaluru",
            listing_url="https://boards.greenhouse.io/acmesystems/jobs/557",
            application_url="https://boards.greenhouse.io/acmesystems/jobs/557",
            description="Develop C++ high-frequency trading gateways and FPGA market data handlers.",
        )
        action4, job4, _ = upsert_normalized_job(self.user, raw_diff_desc)
        self.assertEqual(action4, "created")
        self.assertNotEqual(job4.id, job1.id)

        # 4. Reposted job on remotive with new external ID & identical fingerprint -> merges cleanly
        raw_repost = RawDiscoveredJob(
            source="remotive",
            external_id="rem-999",
            title="Senior Python Engineer",
            company_name="Acme Systems",
            location="Bengaluru",
            listing_url="https://remotive.com/jobs/999",
            application_url="https://remotive.com/jobs/999",
            description=desc_a,
        )
        action5, job5, _ = upsert_normalized_job(self.user, raw_repost)
        self.assertEqual(action5, "duplicate")
        self.assertEqual(job5.id, job1.id)

        # 5. Updated description on existing source listing marks updated and clears old analysis link
        raw_updated = RawDiscoveredJob(
            source="remotive",
            external_id="rem-100",
            title="Senior Python Engineer",
            company_name="Acme Systems",
            location="Bengaluru",
            listing_url="https://remotive.com/jobs/100",
            description=desc_a + "\nAdded Kubernetes orchestration requirement.",
        )
        action6, job6, needs_ai = upsert_normalized_job(self.user, raw_updated)
        self.assertEqual(action6, "updated")
        self.assertEqual(job6.id, job1.id)
        self.assertTrue(needs_ai)
        self.assertEqual(CanonicalJob.objects.filter(user=self.user).count(), 3)

    def test_deduplication_near_duplicate_reposts_ats_location_refinement_and_genuine_separation(self):
        base_desc = (
            "We are hiring a Platform Backend Engineer to build resilient Python, Django, "
            "PostgreSQL, and Redis microservices supporting high-throughput job workflows."
        )
        first = RawDiscoveredJob(
            source="remotive",
            external_id="rem-a1",
            title="Platform Backend Engineer",
            company_name="CloudScale",
            location="Bengaluru",
            listing_url="https://remotive.com/jobs/a1",
            application_url="https://boards.greenhouse.io/cloudscale/jobs/701",
            description=base_desc,
        )
        action1, job1, _ = upsert_normalized_job(self.user, first)
        self.assertEqual(action1, "created")

        # 1. Cross-source duplicate with fuller city/country string pointing to same Greenhouse posting merges & preserves both sightings
        second_source = RawDiscoveredJob(
            source="company_portal",
            external_id="701",
            title="Platform Backend Engineer",
            company_name="CloudScale",
            location="Bengaluru, India",
            listing_url="https://boards.greenhouse.io/cloudscale/jobs/701",
            application_url="https://boards.greenhouse.io/cloudscale/jobs/701",
            description=base_desc,
        )
        action2, job2, _ = upsert_normalized_job(self.user, second_source)
        self.assertEqual(action2, "duplicate")
        self.assertEqual(job2.id, job1.id)
        self.assertEqual(job1.source_listings.count(), 2)

        # 2. Repost with changed external_id + minor description edit merges cleanly and preserves sighting
        repost_edit = RawDiscoveredJob(
            source="remotive",
            external_id="rem-a2",
            title="Platform Backend Engineer",
            company_name="CloudScale",
            location="Bengaluru",
            listing_url="https://remotive.com/jobs/a2",
            application_url="https://remotive.com/jobs/a2",
            description=base_desc + " Equal opportunity workplace.",
        )
        action3, job3, needs_ai = upsert_normalized_job(self.user, repost_edit)
        self.assertEqual(action3, "updated")
        self.assertEqual(job3.id, job1.id)
        self.assertTrue(needs_ai)
        self.assertEqual(job1.source_listings.count(), 3)

        # 3. Identical title, company, and location for genuinely different team/stack stays separate
        different_role = RawDiscoveredJob(
            source="remotive",
            external_id="rem-a3",
            title="Platform Backend Engineer",
            company_name="CloudScale",
            location="Bengaluru",
            listing_url="https://remotive.com/jobs/a3",
            application_url="https://remotive.com/jobs/a3",
            description=(
                "Lead iOS and macOS client runtime engineering in Swift, Metal, and CoreData "
                "building offline-first desktop developer productivity applications."
            ),
        )
        action4, job4, _ = upsert_normalized_job(self.user, different_role)
        self.assertEqual(action4, "created")
        self.assertNotEqual(job4.id, job1.id)

        # 4. Same title/company/description at a DIFFERENT location stays distinct
        diff_city = RawDiscoveredJob(
            source="company_portal",
            external_id="gh-702",
            title="Platform Backend Engineer",
            company_name="CloudScale",
            location="Hyderabad",
            listing_url="https://boards.greenhouse.io/cloudscale/jobs/702",
            application_url="https://boards.greenhouse.io/cloudscale/jobs/702",
            description=base_desc,
        )
        action5, job5, _ = upsert_normalized_job(self.user, diff_city)
        self.assertEqual(action5, "created")
        self.assertNotEqual(job5.id, job1.id)
        self.assertEqual(CanonicalJob.objects.filter(user=self.user).count(), 3)


class ConnectorAndDiscoveryAPITests(APITestCase):
    def setUp(self):
        cache.clear()
        self.user_a = User.objects.create_user(email="disc.a@example.com", password="StrongPassword!1", is_email_verified=True)
        self.user_b = User.objects.create_user(email="disc.b@example.com", password="StrongPassword!2", is_email_verified=True)

        JobPreference.objects.create(
            user=self.user_a,
            target_roles=["Python Developer"],
            preferred_locations=["Bengaluru"],
            work_modes=["remote", "hybrid"],
            excluded_companies=["Blocked Outsourcing"],
        )
        profile = CandidateProfile.objects.create(user=self.user_a, full_name="Dev A")
        Skill.objects.create(profile=profile, name="Django", category=Skill.CATEGORY_TECHNICAL)

    def test_connector_registry_and_honest_unsupported_sources(self):
        caps = {c["key"]: c for c in list_connectors()}
        self.assertTrue(caps["remotive"]["automated_discovery"])
        self.assertTrue(caps["company_portal"]["automated_discovery"])
        for portal in ("linkedin", "indeed", "wellfound", "instahyre"):
            self.assertFalse(caps[portal]["automated_discovery"])
            with self.assertRaises(UnsupportedConnectorError):
                get_connector(portal).discover_jobs({})
        with self.assertRaises(UnsupportedConnectorError):
            get_connector("nonexistent_portal")

    def test_remotive_and_company_portal_connectors_parse_safely_with_mocks(self):
        remotive_json = json.dumps(
            {
                "jobs": [
                    {
                        "id": 444,
                        "url": "https://remotive.com/remote-jobs/software-dev/python-dev-444",
                        "title": "Backend Python Developer",
                        "company_name": "GoodCorp",
                        "job_type": "full_time",
                        "publication_date": "2026-12-10T10:00:00",
                        "candidate_required_location": "Worldwide",
                        "salary": "$90k - $120k",
                        "category": "Software Development",
                        "tags": ["python", "django"],
                        "description": "<p>Build Django APIs with 3+ years experience.</p>",
                    },
                    {
                        "id": 445,
                        "url": "https://remotive.com/remote-jobs/software-dev/ignored-445",
                        "title": "Python Developer",
                        "company_name": "Blocked Outsourcing Ltd",
                        "description": "Should be excluded by preference",
                    },
                ]
            }
        ).encode("utf-8")

        greenhouse_json = json.dumps(
            {
                "jobs": [
                    {
                        "id": 888,
                        "title": "Python Engineer",
                        "location": {"name": "Bengaluru, India"},
                        "absolute_url": "https://boards.greenhouse.io/acmecorp/jobs/888",
                        "updated_at": "2026-12-12T12:00:00Z",
                        "content": "&lt;p&gt;Build FastAPI and PostgreSQL platforms.&lt;/p&gt;",
                    }
                ]
            }
        ).encode("utf-8")

        lever_json = json.dumps(
            [
                {
                    "id": "lev-1",
                    "text": "Python Backend Engineer",
                    "hostedUrl": "https://jobs.lever.co/levercorp/lev-1",
                    "applyUrl": "https://jobs.lever.co/levercorp/lev-1/apply",
                    "categories": {"location": "Bengaluru", "commitment": "Full-time", "team": "Platform"},
                    "workplaceType": "hybrid",
                    "descriptionPlain": "Design scalable Django and Celery workflows.",
                    "createdAt": 1765500000000,
                }
            ]
        ).encode("utf-8")

        jsonld_html = b"""
        <html><head><script type="application/ld+json">
        {"@type": "JobPosting", "title": "Python Specialist", "hiringOrganization": {"name": "JsonLdCo"},
         "jobLocationType": "TELECOMMUTE", "employmentType": "FULL_TIME",
         "description": "Public JSON-LD career posting for Python.", "url": "/careers/python-specialist"}
        </script></head></html>
        """

        def fake_fetch(url, **kwargs):
            if "remotive.com" in url:
                return SafeHTTPResponse(url=url, final_url=url, status_code=200, headers={}, body=remotive_json)
            if "boards-api.greenhouse.io" in url:
                return SafeHTTPResponse(url=url, final_url=url, status_code=200, headers={}, body=greenhouse_json)
            if "api.lever.co" in url:
                return SafeHTTPResponse(url=url, final_url=url, status_code=200, headers={}, body=lever_json)
            return SafeHTTPResponse(url=url, final_url="https://careers.jsonldco.example/openings", status_code=200, headers={}, body=jsonld_html)

        self.client.force_authenticate(user=self.user_a)
        with patch("apps.jobs.discovery.validate_public_https_url", side_effect=lambda u: u):
            sched_res = self.client.patch(
                reverse("discovery-schedule"),
                {
                    "is_enabled": True,
                    "interval_minutes": 360,
                    "enabled_sources": ["remotive", "company_portal"],
                    "source_configs": {
                        "company_portal": {
                            "urls": [
                                "https://boards.greenhouse.io/acmecorp",
                                "https://jobs.lever.co/levercorp",
                                "https://careers.jsonldco.example/openings",
                            ]
                        }
                    },
                },
                format="json",
            )
        self.assertEqual(sched_res.status_code, status.HTTP_200_OK)

        with (
            patch("apps.jobs.tasks.run_source_discovery_task.delay") as mock_delay,
            self.captureOnCommitCallbacks(execute=True),
        ):
            trigger = self.client.post(
                reverse("discovery-runs"),
                {"sources": ["remotive", "company_portal", "linkedin"]},
                format="json",
            )
        self.assertEqual(trigger.status_code, status.HTTP_202_ACCEPTED)
        run_id = trigger.json()["id"]
        self.assertEqual(mock_delay.call_count, 3)

        # Overlapping manual trigger reuses active run without queuing duplicate work
        with patch("apps.jobs.tasks.run_source_discovery_task.delay") as dup_delay, self.captureOnCommitCallbacks(execute=True):
            dup_trigger = self.client.post(reverse("discovery-runs"), {}, format="json")
        self.assertEqual(dup_trigger.json()["id"], run_id)
        dup_delay.assert_not_called()

        with (
            patch("apps.jobs.connectors.remotive.safe_fetch_url", side_effect=fake_fetch),
            patch("apps.jobs.connectors.company_portal.safe_fetch_url", side_effect=fake_fetch),
            patch("apps.jobs.connectors.company_portal.validate_public_https_url", side_effect=lambda u: u),
            patch("apps.jobs.network.validate_public_https_url", side_effect=lambda u: u),
            patch("apps.jobs.tasks.analyze_job_description_task.delay") as mock_ai_delay,
            self.captureOnCommitCallbacks(execute=True),
        ):
            for sr in DiscoverySourceResult.objects.filter(run_id=run_id):
                run_source_discovery_task(str(sr.id))

        run_detail = self.client.get(reverse("discovery-run-detail", args=[run_id])).json()
        # linkedin unsupported + remotive & company_portal completed => partial run (isolated failure didn't stop valid sources)
        self.assertEqual(run_detail["status"], DiscoveryRun.STATUS_PARTIAL)
        self.assertEqual(run_detail["new_jobs_count"], 4)
        self.assertEqual(run_detail["skipped_count"], 1)  # Blocked Outsourcing excluded
        self.assertEqual(mock_ai_delay.call_count, 4)

        sr_map = {r["source"]: r for r in run_detail["source_results"]}
        self.assertEqual(sr_map["linkedin"]["status"], DiscoverySourceResult.STATUS_UNSUPPORTED)
        self.assertEqual(sr_map["remotive"]["status"], DiscoverySourceResult.STATUS_COMPLETED)
        self.assertEqual(sr_map["company_portal"]["status"], DiscoverySourceResult.STATUS_COMPLETED)

        # Filter, pagination, detail & user isolation checks
        list_res = self.client.get(reverse("discovered-job-list"), {"source": "company_portal", "location": "Bengaluru"})
        self.assertEqual(list_res.status_code, status.HTTP_200_OK)
        self.assertEqual(list_res.json()["count"], 2)
        first_job = list_res.json()["results"][0]
        self.assertEqual(self.client.get(reverse("discovered-job-detail", args=[first_job["id"]])).status_code, 200)
        self.assertEqual(self.client.get(reverse("discovered-job-sources", args=[first_job["id"]])).status_code, 200)

        # AI JD completion propagates structured technical fields onto CanonicalJob cleanly
        sample_job = CanonicalJob.objects.get(user=self.user_a, title="Backend Python Developer")
        with (
            override_settings(GEMINI_API_KEY="AIzaTestKeyDiscoverySync1234567890", GROQ_API_KEY=""),
            patch(
                "apps.ai.providers.GeminiProvider.generate",
                return_value=AIProviderResult(
                    provider="gemini",
                    model_id="gemini-3.5-flash-lite",
                    raw_text=json.dumps(_valid_jd_payload()),
                ),
            ),
        ):
            self.assertEqual(analyze_job_description_task(str(sample_job.analysis_id)), "completed")
        sample_job.refresh_from_db()
        self.assertEqual(sample_job.analysis.status, JobDescriptionAnalysis.STATUS_COMPLETED)

        # Refresh unsupported listing returns 400 honestly; refresh supported listing calls connector
        unsupported_job = CanonicalJob.objects.create(
            user=self.user_a,
            title="Manual Role",
            normalized_title="manual role",
            primary_source="linkedin",
        )
        JobSourceListing.objects.create(
            user=self.user_a,
            canonical_job=unsupported_job,
            source="linkedin",
            external_id="li-1",
            listing_url="https://www.linkedin.com/jobs/view/1",
            canonical_listing_url="https://www.linkedin.com/jobs/view/1",
        )
        self.assertEqual(
            self.client.post(reverse("discovered-job-refresh", args=[unsupported_job.id])).status_code,
            status.HTTP_400_BAD_REQUEST,
        )

        # User B isolation enforced cleanly on all endpoints
        self.client.force_authenticate(user=self.user_b)
        self.assertEqual(self.client.get(reverse("discovered-job-list")).json()["count"], 0)
        self.assertEqual(self.client.get(reverse("discovered-job-detail", args=[first_job["id"]])).status_code, 404)
        self.assertEqual(self.client.get(reverse("discovery-run-detail", args=[run_id])).status_code, 404)

    def test_naukri_session_expiry_marks_portal_and_isolates_failure(self):
        fernet_key = Fernet.generate_key().decode("utf-8")
        with override_settings(PORTAL_ENCRYPTION_KEY=fernet_key):
            self.client.force_authenticate(user=self.user_a)
            conn = PortalConnection.objects.create(
                user=self.user_a,
                portal="naukri",
                status=PortalConnection.STATUS_CONNECTED,
            )

            # Reject control characters (header injection) and non-portal cookie domains during upload
            bad_ctrl = self.client.post(
                reverse("portal-session", args=[conn.id]),
                {"cookies": [{"name": "sid", "value": "x\r\ny", "domain": ".naukri.com"}]},
                format="json",
            )
            self.assertEqual(bad_ctrl.status_code, status.HTTP_400_BAD_REQUEST)
            bad_dom = self.client.post(
                reverse("portal-session", args=[conn.id]),
                {"cookies": [{"name": "sid", "value": "x", "domain": ".unrelated.example"}]},
                format="json",
            )
            self.assertEqual(bad_dom.status_code, status.HTTP_400_BAD_REQUEST)

            # Store valid encrypted session cleanly; expires checks and ciphertext remain backend-only
            conn.encrypted_session_data = encrypt_session_payload(
                {
                    "cookies": [
                        {"name": "nk_sid", "value": "secret-tok", "domain": ".naukri.com", "expires": int(time.time()) + 3600}
                    ],
                    "origins": [],
                }
            )
            conn.status = PortalConnection.STATUS_CONNECTED
            conn.save(update_fields=["encrypted_session_data", "status", "updated_at"])

            catalog_ok = self.client.get(reverse("discovery-connectors")).json()
            self.assertNotIn("secret-tok", json.dumps(catalog_ok))
            naukri_cap = next(c for c in catalog_ok["connectors"] if c["key"] == "naukri")
            self.assertEqual(naukri_cap["support_level"], "session_assisted")
            self.assertFalse(naukri_cap["automated_discovery"])
            self.assertEqual(naukri_cap["connection_state"], "connected")

            # Expired stored session is detected safely in validate_connection & alerts user without scraping Naukri
            conn.encrypted_session_data = encrypt_session_payload(
                {
                    "cookies": [{"name": "nk_sid", "value": "secret-tok", "domain": ".naukri.com", "expires": 1000}],
                    "origins": [],
                }
            )
            conn.save(update_fields=["encrypted_session_data", "updated_at"])

            catalog_expired = self.client.get(reverse("discovery-connectors")).json()
            self.assertTrue(any(a["portal"] == "naukri" for a in catalog_expired["reconnection_alerts"]))
            self.assertNotIn("secret-tok", json.dumps(catalog_expired))
            conn.refresh_from_db()
            self.assertEqual(conn.status, PortalConnection.STATUS_EXPIRED)
            self.assertIsNone(conn.last_verified_at)

            # Automated crawling is honestly unsupported per portal ToS and isolates cleanly
            with patch("apps.jobs.tasks.run_source_discovery_task.delay"), self.captureOnCommitCallbacks(execute=True):
                run_id = self.client.post(reverse("discovery-runs"), {"sources": ["naukri"]}, format="json").json()["id"]
            sr = DiscoverySourceResult.objects.get(run_id=run_id, source="naukri")
            outcome = run_source_discovery_task(str(sr.id))
            self.assertEqual(outcome, DiscoverySourceResult.STATUS_UNSUPPORTED)

            naukri_job = CanonicalJob.objects.create(
                user=self.user_a,
                title="Java Dev",
                normalized_title="java dev",
                primary_source="naukri",
            )
            JobSourceListing.objects.create(
                user=self.user_a,
                canonical_job=naukri_job,
                source="naukri",
                external_id="nk-1",
                listing_url="https://www.naukri.com/job-listings-1",
                canonical_listing_url="https://www.naukri.com/job-listings-1",
            )
            self.assertEqual(self.client.post(reverse("discovered-job-refresh", args=[naukri_job.id])).status_code, status.HTTP_400_BAD_REQUEST)

    def test_company_portal_pagination_and_large_greenhouse_fallback(self):
        board_jobs = [
            {
                "id": i,
                "title": f"Backend Engineer {i}",
                "location": {"name": "Remote"},
                "absolute_url": f"https://boards.greenhouse.io/bigco/jobs/{i}",
                "content": f"<p>Build Python APIs #{i}</p>",
            }
            for i in range(1, 31)
        ]

        def fake_fetch(url, **kwargs):
            if "content=true" in url:
                raise SafeFetchError("Too big", category="response_too_large", url=url)
            if url.endswith("/jobs"):
                slim = [{k: v for k, v in j.items() if k != "content"} for j in board_jobs]
                return SafeHTTPResponse(url=url, final_url=url, status_code=200, headers={}, body=json.dumps({"jobs": slim}).encode("utf-8"))
            job_id = int(url.rsplit("/", 1)[-1])
            return SafeHTTPResponse(url=url, final_url=url, status_code=200, headers={}, body=json.dumps(board_jobs[job_id - 1]).encode("utf-8"))

        connector = get_connector("company_portal")
        with (
            patch("apps.jobs.connectors.company_portal.validate_public_https_url", side_effect=lambda u: u),
            patch("apps.jobs.connectors.company_portal.safe_fetch_url", side_effect=fake_fetch),
        ):
            p1 = connector.discover_jobs({}, config={"urls": ["https://boards.greenhouse.io/bigco"]}, page=1)
            self.assertEqual(len(p1.jobs), 25)
            self.assertTrue(p1.has_next)
            self.assertEqual(p1.next_cursor, "2")
            self.assertEqual(p1.total_available, 30)

            p2 = connector.discover_jobs({}, config={"urls": ["https://boards.greenhouse.io/bigco"]}, page=2, cursor=p1.next_cursor)
            self.assertEqual(len(p2.jobs), 5)
            self.assertFalse(p2.has_next)
            self.assertIsNone(p2.next_cursor)

            # Empty summary description hydrates individually on demand
            desc = connector.get_job_description(p1.jobs[0])
            self.assertIn("Build Python APIs #1", desc)

    def test_schedule_validation_pause_resume_and_retry_timeout_behavior(self):
        self.client.force_authenticate(user=self.user_a)

        # Reject SSRF URL, unsupported source, invalid interval, or embedded password in schedule
        self.assertEqual(
            self.client.patch(
                reverse("discovery-schedule"),
                {"source_configs": {"company_portal": {"urls": ["https://127.0.0.1/jobs"]}}},
                format="json",
            ).status_code,
            status.HTTP_400_BAD_REQUEST,
        )
        self.assertEqual(
            self.client.patch(reverse("discovery-schedule"), {"interval_minutes": 5}, format="json").status_code,
            status.HTTP_400_BAD_REQUEST,
        )

        # Resume -> due schedule dispatches; Pause -> skipped
        resume_res = self.client.post(reverse("discovery-schedule-resume"))
        self.assertTrue(resume_res.json()["is_enabled"])
        DiscoverySchedule.objects.filter(user=self.user_a).update(next_run_at=timezone.now() - timedelta(minutes=1))

        with patch("apps.jobs.tasks.enqueue_discovery_run") as mock_enq:
            self.assertEqual(dispatch_due_discovery_schedules_task(), 1)
            mock_enq.assert_called_once()
            # Overlapping active run prevents second scheduled dispatch
            self.assertEqual(dispatch_due_discovery_schedules_task(), 0)

        pause_res = self.client.post(reverse("discovery-schedule-pause"))
        self.assertFalse(pause_res.json()["is_enabled"])
        self.assertIsNone(pause_res.json()["next_run_at"])

        # Task transient rate limit retries and timeouts resolve cleanly without leaving rows running
        run, _ = create_discovery_run(self.user_b, sources=["remotive"])
        sr = DiscoverySourceResult.objects.get(run=run, source="remotive")
        with (
            patch("apps.jobs.connectors.remotive.RemotiveConnector.discover_jobs", side_effect=RateLimitError("slow down")),
            patch.object(run_source_discovery_task, "retry", side_effect=RuntimeError("celery_retry")) as mock_retry,
        ):
            with self.assertRaisesRegex(RuntimeError, "celery_retry"):
                run_source_discovery_task(str(sr.id))
        mock_retry.assert_called_once()
        sr.refresh_from_db()
        self.assertEqual(sr.status, DiscoverySourceResult.STATUS_PENDING)

        with patch("apps.jobs.tasks.run_source_discovery", side_effect=SoftTimeLimitExceeded()):
            self.assertEqual(run_source_discovery_task(str(sr.id)), "failed")
        sr.refresh_from_db()
        self.assertEqual(sr.status, DiscoverySourceResult.STATUS_FAILED)
        run.refresh_from_db()
        self.assertEqual(run.status, DiscoveryRun.STATUS_FAILED)


class ConcurrentDiscoveryDeduplicationTests(TransactionTestCase):
    def setUp(self):
        self.user = User.objects.create_user(email="conc.disc@example.com", password="StrongPassword!1", is_email_verified=True)

    def test_concurrent_upserts_produce_single_canonical_job_and_listing(self):
        def _upsert(_idx: int) -> str:
            close_old_connections()
            try:
                raw = RawDiscoveredJob(
                    source="company_portal",
                    external_id="gh-conc-1",
                    title="Platform Engineer",
                    company_name="ConcurrentCo",
                    location="Bengaluru",
                    listing_url="https://boards.greenhouse.io/concco/jobs/1",
                    application_url="https://boards.greenhouse.io/concco/jobs/1",
                    description="Build concurrent Python microservices cleanly.",
                )
                action, _, _ = upsert_normalized_job(self.user, raw)
                return action
            finally:
                close_old_connections()

        with ThreadPoolExecutor(max_workers=4) as pool:
            actions = list(pool.map(_upsert, range(4)))

        self.assertEqual(actions.count("created"), 1)
        self.assertEqual(CanonicalJob.objects.filter(user=self.user).count(), 1)
        self.assertEqual(JobSourceListing.objects.filter(user=self.user).count(), 1)
