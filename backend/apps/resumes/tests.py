from datetime import timedelta
import io
import json
import tempfile
import zipfile
from pathlib import Path
from unittest.mock import MagicMock, patch

import docx
import pymupdf
from celery.exceptions import SoftTimeLimitExceeded
from django.contrib.auth import get_user_model
from django.core.files.uploadedfile import SimpleUploadedFile
from django.db import DatabaseError, OperationalError
from django.test import override_settings
from django.urls import reverse
from django.utils import timezone
from rest_framework import status
from rest_framework.exceptions import ValidationError
from rest_framework.test import APITestCase

from apps.ai.types import AIProviderResult
from apps.candidates.models import CandidateProfile, Certification, Education, Experience, Internship, Language, Project, Skill

from .intelligence import redact_resume_pii
from .models import Resume, ResumeExtraction, ResumeIntelligence
from .parser import ResumeExtractionError, extract_text
from .storage import LocalResumeStorage, ResumeStorageError, SupabaseResumeStorage, get_resume_storage
from .tasks import analyze_resume_task, process_resume_task
from .validators import sanitize_filename

User = get_user_model()

SAMPLE_RESUME_TEXT = """Jane Doe
jane.doe@example.com | +91 9876543210 | Location: Bengaluru, India
https://linkedin.com/in/janedoe | https://github.com/janedoe

Summary
Backend engineer focused on Python, Django, and distributed task queues.

Technical Skills
Python, Django, PostgreSQL, Redis, Celery

Non-Technical Skills
Communication, Leadership

Education
B.Tech in Computer Science | Pune Institute of Technology | Aug 2019 - May 2023 | CGPA: 8.9

Experience
Software Engineer at Acme Cloud | Jun 2023 - Present
- Built REST APIs with Django and PostgreSQL.

Internships
Backend Intern | Beta Systems | Jan 2023 - May 2023
- Automated PDF extraction pipelines.

Projects
HireFlow | Python, Django, Celery
- Automated job matching and resume library backend.

Certifications
AWS Certified Developer - Amazon Web Services

Languages
English (Fluent), Hindi (Native)
"""


def _make_pdf_bytes(text: str = SAMPLE_RESUME_TEXT) -> bytes:
    doc = pymupdf.open()
    page = doc.new_page()
    y = 40
    for line in text.splitlines():
        page.insert_text((40, y), line, fontsize=10)
        y += 14
        if y > 760:
            page = doc.new_page()
            y = 40
    data = doc.tobytes()
    doc.close()
    return data


def _make_blank_pdf_bytes() -> bytes:
    doc = pymupdf.open()
    doc.new_page()
    data = doc.tobytes()
    doc.close()
    return data


def _make_docx_bytes(text: str = SAMPLE_RESUME_TEXT) -> bytes:
    document = docx.Document()
    for line in text.splitlines():
        document.add_paragraph(line)
    buf = io.BytesIO()
    document.save(buf)
    return buf.getvalue()


class ResumeLibraryTests(APITestCase):
    def setUp(self):
        self.temp_dir = tempfile.TemporaryDirectory()
        self.override = override_settings(PRIVATE_STORAGE_ROOT=Path(self.temp_dir.name))
        self.override.enable()

        self.user_a = User.objects.create_user(
            email="user.a@example.com",
            password="StrongPassword!1",
            is_email_verified=True,
        )
        self.user_b = User.objects.create_user(
            email="user.b@example.com",
            password="StrongPassword!2",
            is_email_verified=True,
        )
        self.list_url = reverse("resume-list-create")

    def tearDown(self):
        self.override.disable()
        self.temp_dir.cleanup()

    def _upload(self, user, filename: str, data: bytes, content_type: str, **extra):
        self.client.force_authenticate(user=user)
        uploaded = SimpleUploadedFile(filename, data, content_type=content_type)
        payload = {"file": uploaded, **extra}
        with (
            patch("apps.resumes.tasks.process_resume_task.delay") as mock_delay,
            self.captureOnCommitCallbacks(execute=True),
        ):
            response = self.client.post(self.list_url, payload, format="multipart")
        return response, mock_delay

    def test_frontend_resumes_page_renders(self):
        res = self.client.get(reverse("resumes-page"))
        self.assertEqual(res.status_code, 200)
        self.assertContains(res, "Resume Library")
        self.assertContains(res, "/static/js/resumes.js")

    def test_unauthenticated_access_rejected(self):
        self.assertEqual(self.client.get(self.list_url).status_code, status.HTTP_403_FORBIDDEN)
        self.assertEqual(self.client.post(self.list_url, {}).status_code, status.HTTP_403_FORBIDDEN)

    def test_pdf_and_docx_upload_validation_and_duplicate_filenames(self):
        pdf_bytes = _make_pdf_bytes()
        docx_bytes = _make_docx_bytes()

        res1, delay1 = self._upload(self.user_a, "my_resume.pdf", pdf_bytes, "application/pdf", title="Primary CV")
        self.assertEqual(res1.status_code, status.HTTP_201_CREATED)
        self.assertEqual(res1.json()["file_format"], "pdf")
        self.assertEqual(res1.json()["processing_status"], Resume.STATUS_PENDING)
        self.assertNotIn("storage_key", res1.json())
        delay1.assert_called_once_with(res1.json()["id"])

        res2, _ = self._upload(
            self.user_a,
            "my_resume.pdf",
            pdf_bytes,
            "application/pdf",
        )
        self.assertEqual(res2.status_code, status.HTTP_201_CREATED)
        self.assertNotEqual(res1.json()["id"], res2.json()["id"])

        res_docx, delay_docx = self._upload(
            self.user_a,
            "cv.docx",
            docx_bytes,
            "application/vnd.openxmlformats-officedocument.wordprocessingml.document",
        )
        self.assertEqual(res_docx.status_code, status.HTTP_201_CREATED)
        self.assertEqual(res_docx.json()["file_format"], "docx")
        delay_docx.assert_called_once_with(res_docx.json()["id"])

        # Invalid extension (.doc)
        bad_ext, _ = self._upload(self.user_a, "old.doc", b"not-supported", "application/msword")
        self.assertEqual(bad_ext.status_code, status.HTTP_400_BAD_REQUEST)

        # Invalid content disguised as PDF
        bad_pdf, _ = self._upload(self.user_a, "fake.pdf", b"plain text not pdf", "application/pdf")
        self.assertEqual(bad_pdf.status_code, status.HTTP_400_BAD_REQUEST)

        # Path traversal filename and storage path escape rejected
        with self.assertRaises(ValidationError):
            sanitize_filename("../evil.pdf")
        with self.assertRaises(ValidationError):
            sanitize_filename("dir/evil.pdf")

        local_storage = LocalResumeStorage(Path(self.temp_dir.name))
        with self.assertRaises(ResumeStorageError):
            local_storage.read("../escape.pdf")

        # Invalid ZIP content disguised as DOCX
        bad_docx, _ = self._upload(
            self.user_a,
            "fake.docx",
            b"not a zip",
            "application/vnd.openxmlformats-officedocument.wordprocessingml.document",
        )
        self.assertEqual(bad_docx.status_code, status.HTTP_400_BAD_REQUEST)

        # Macro-enabled archive disguised as DOCX
        macro_buf = io.BytesIO()
        with zipfile.ZipFile(macro_buf, "w") as zf:
            zf.writestr("[Content_Types].xml", "<Types/>")
            zf.writestr("word/document.xml", "<w:document/>")
            zf.writestr("word/vbaProject.bin", b"macro")
        macro_res, _ = self._upload(
            self.user_a,
            "macro.docx",
            macro_buf.getvalue(),
            "application/vnd.openxmlformats-officedocument.wordprocessingml.document",
        )
        self.assertEqual(macro_res.status_code, status.HTTP_400_BAD_REQUEST)

        # Oversized upload
        with override_settings(RESUME_MAX_UPLOAD_BYTES=100):
            oversized, _ = self._upload(self.user_a, "big.pdf", pdf_bytes, "application/pdf")
        self.assertEqual(oversized.status_code, status.HTTP_400_BAD_REQUEST)

    def test_library_crud_download_preferred_and_cross_user_isolation(self):
        pdf_bytes = _make_pdf_bytes()
        r1 = self._upload(self.user_a, "r1.pdf", pdf_bytes, "application/pdf", is_preferred="true")[0].json()
        r2 = self._upload(self.user_a, "r2.pdf", pdf_bytes, "application/pdf")[0].json()

        self.assertTrue(Resume.objects.get(pk=r1["id"]).is_preferred)
        self.assertFalse(Resume.objects.get(pk=r2["id"]).is_preferred)

        # Switch preferred
        pref_res = self.client.post(reverse("resume-set-preferred", args=[r2["id"]]))
        self.assertEqual(pref_res.status_code, status.HTTP_200_OK)
        self.assertFalse(Resume.objects.get(pk=r1["id"]).is_preferred)
        self.assertTrue(Resume.objects.get(pk=r2["id"]).is_preferred)

        # Rename
        rename_res = self.client.patch(
            reverse("resume-detail", args=[r2["id"]]),
            {"title": "Updated Title"},
            format="json",
        )
        self.assertEqual(rename_res.status_code, status.HTTP_200_OK)
        self.assertEqual(rename_res.json()["title"], "Updated Title")

        # Download returns exact bytes & security headers
        dl_res = self.client.get(reverse("resume-download", args=[r2["id"]]))
        self.assertEqual(dl_res.status_code, status.HTTP_200_OK)
        self.assertEqual(dl_res.content, pdf_bytes)
        self.assertEqual(dl_res["X-Content-Type-Options"], "nosniff")
        self.assertIn("attachment;", dl_res["Content-Disposition"])

        # Stored file is NOT exposed under /media/
        stored_key = Resume.objects.get(pk=r2["id"]).storage_key
        self.assertEqual(self.client.get(f"/media/{stored_key}").status_code, status.HTTP_404_NOT_FOUND)

        # User B cannot list, view, rename, download, set-preferred, retry, or delete User A's resumes
        self.client.force_authenticate(user=self.user_b)
        self.assertEqual(self.client.get(self.list_url).json(), [])
        for target_url in [
            reverse("resume-detail", args=[r2["id"]]),
            reverse("resume-download", args=[r2["id"]]),
            reverse("resume-extraction", args=[r2["id"]]),
        ]:
            self.assertEqual(self.client.get(target_url).status_code, status.HTTP_404_NOT_FOUND)
        self.assertEqual(
            self.client.patch(reverse("resume-detail", args=[r2["id"]]), {"title": "Hack"}, format="json").status_code,
            status.HTTP_404_NOT_FOUND,
        )
        self.assertEqual(
            self.client.post(reverse("resume-set-preferred", args=[r2["id"]])).status_code,
            status.HTTP_404_NOT_FOUND,
        )
        self.assertEqual(
            self.client.delete(reverse("resume-detail", args=[r2["id"]])).status_code,
            status.HTTP_404_NOT_FOUND,
        )

        # User A deletes r1 -> file removed from local storage
        self.client.force_authenticate(user=self.user_a)
        r1_key = Resume.objects.get(pk=r1["id"]).storage_key
        with self.captureOnCommitCallbacks(execute=True):
            del_res = self.client.delete(reverse("resume-detail", args=[r1["id"]]))
        self.assertEqual(del_res.status_code, status.HTTP_204_NO_CONTENT)
        self.assertFalse((Path(self.temp_dir.name) / r1_key).exists())

    def test_pdf_and_docx_parsing_and_profile_separation(self):
        # Pre-existing verified profile must NOT be overwritten automatically
        profile = CandidateProfile.objects.create(
            user=self.user_a,
            full_name="Verified Existing Name",
            city="Mumbai",
            phone="+91 9999999999",
        )

        res = self._upload(self.user_a, "jane.pdf", _make_pdf_bytes(), "application/pdf")[0]
        resume_id = res.json()["id"]

        result = process_resume_task(resume_id)
        self.assertEqual(result, "completed")

        # Duplicate task call skips cleanly
        self.assertEqual(process_resume_task(resume_id), "skipped")

        resume = Resume.objects.get(pk=resume_id)
        self.assertEqual(resume.processing_status, Resume.STATUS_COMPLETED)
        self.assertIsNotNone(resume.parsed_at)

        ext_res = self.client.get(reverse("resume-extraction", args=[resume_id]))
        self.assertEqual(ext_res.status_code, status.HTTP_200_OK)
        ext_data = ext_res.json()
        self.assertNotIn("raw_text", ext_data)

        parsed = ext_data["reviewed_data"]
        self.assertEqual(parsed["personal"]["full_name"], "Jane Doe")
        self.assertEqual(parsed["personal"]["contact_email"], "jane.doe@example.com")
        self.assertEqual(parsed["personal"]["location"], "Bengaluru, India")
        self.assertIn("Python", parsed["technical_skills"])
        self.assertIn("Communication", parsed["non_technical_skills"])
        self.assertEqual(len(parsed["education"]), 1)
        self.assertEqual(len(parsed["experience"]), 1)
        self.assertEqual(len(parsed["internships"]), 1)
        self.assertEqual(len(parsed["projects"]), 1)
        self.assertEqual(len(parsed["certifications"]), 1)
        self.assertEqual(len(parsed["languages"]), 2)

        # Profile remains unchanged automatically; conflicts are surfaced
        profile.refresh_from_db()
        self.assertEqual(profile.full_name, "Verified Existing Name")
        conflict_fields = {c["field"] for c in ext_data["conflicts_with_profile"]}
        self.assertIn("full_name", conflict_fields)
        self.assertIn("city", conflict_fields)

        # User edits reviewed extraction
        patch_res = self.client.patch(
            reverse("resume-extraction", args=[resume_id]),
            {"reviewed_data": {"personal": {"location": "Pune"}, "summary": "Updated summary"}},
            format="json",
        )
        self.assertEqual(patch_res.status_code, status.HTTP_200_OK)
        self.assertTrue(patch_res.json()["is_user_reviewed"])
        self.assertEqual(patch_res.json()["extracted_data"]["personal"]["location"], "Bengaluru, India")
        self.assertEqual(patch_res.json()["reviewed_data"]["personal"]["location"], "Pune")

        # User confirms sections WITHOUT overwrite_existing -> conflicts preserved, blank summary & sections added
        confirm_res = self.client.post(
            reverse("resume-confirm-profile", args=[resume_id]),
            {
                "personal_fields": ["full_name", "city", "summary"],
                "sections": [
                    "education",
                    "technical_skills",
                    "non_technical_skills",
                    "experience",
                    "internships",
                    "projects",
                    "certifications",
                    "languages",
                ],
                "overwrite_existing": False,
            },
            format="json",
        )
        self.assertEqual(confirm_res.status_code, status.HTTP_200_OK)
        profile.refresh_from_db()
        self.assertEqual(profile.full_name, "Verified Existing Name")
        self.assertEqual(profile.city, "Mumbai")
        self.assertEqual(profile.summary, "Updated summary")
        self.assertIn("full_name", confirm_res.json()["skipped_existing"])
        self.assertGreaterEqual(Skill.objects.filter(profile=profile).count(), 7)
        self.assertEqual(Education.objects.filter(profile=profile).count(), 1)
        self.assertEqual(Experience.objects.filter(profile=profile).count(), 1)
        self.assertEqual(Internship.objects.filter(profile=profile).count(), 1)
        self.assertEqual(Project.objects.filter(profile=profile).count(), 1)
        self.assertEqual(Certification.objects.filter(profile=profile).count(), 1)
        self.assertEqual(Language.objects.filter(profile=profile).count(), 2)

        # Explicit overwrite_existing=True updates conflicting fields
        overwrite_res = self.client.post(
            reverse("resume-confirm-profile", args=[resume_id]),
            {"personal_fields": ["city"], "sections": [], "overwrite_existing": True},
            format="json",
        )
        self.assertEqual(overwrite_res.status_code, status.HTTP_200_OK)
        profile.refresh_from_db()
        self.assertEqual(profile.city, "Pune")

        # Invalid personal phone in reviewed_data returns 400 rather than 500
        self.client.patch(
            reverse("resume-extraction", args=[resume_id]),
            {"reviewed_data": {"personal": {"phone": "bad-phone"}}},
            format="json",
        )
        invalid_sync = self.client.post(
            reverse("resume-confirm-profile", args=[resume_id]),
            {"personal_fields": ["phone"], "sections": [], "overwrite_existing": True},
            format="json",
        )
        self.assertEqual(invalid_sync.status_code, status.HTTP_400_BAD_REQUEST)

        # DOCX parsing also extracts cleanly
        docx_id = self._upload(
            self.user_b,
            "jane.docx",
            _make_docx_bytes(),
            "application/vnd.openxmlformats-officedocument.wordprocessingml.document",
        )[0].json()["id"]
        self.assertEqual(process_resume_task(docx_id), "completed")
        docx_ext = ResumeExtraction.objects.get(resume_id=docx_id)
        self.assertEqual(docx_ext.reviewed_data["personal"]["full_name"], "Jane Doe")

    def test_missing_sections_uncertain_values_failure_and_retry(self):
        # Sparse PDF with partial dates and missing sections
        sparse_pdf = _make_pdf_bytes("Alex\nSkills\nPython\nExperience\nDeveloper | 2021 - 2023")
        sparse_id = self._upload(self.user_a, "sparse.pdf", sparse_pdf, "application/pdf")[0].json()["id"]
        self.assertEqual(process_resume_task(sparse_id), "completed")
        sparse_ext = ResumeExtraction.objects.get(resume_id=sparse_id)
        self.assertIn("certifications", sparse_ext.missing_sections)
        self.assertIn("education", sparse_ext.missing_sections)
        self.assertTrue(len(sparse_ext.uncertain_fields) >= 1)

        # Empty/unreadable PDF fails safely and can be retried after file is replaced/fixed
        blank_id = self._upload(self.user_a, "blank.pdf", _make_blank_pdf_bytes(), "application/pdf")[0].json()["id"]
        self.assertEqual(process_resume_task(blank_id), "failed")
        blank_resume = Resume.objects.get(pk=blank_id)
        self.assertEqual(blank_resume.processing_status, Resume.STATUS_FAILED)
        self.assertTrue(blank_resume.processing_error)

        # Completed resume cannot be retried
        self.assertEqual(
            self.client.post(reverse("resume-retry", args=[sparse_id])).status_code,
            status.HTTP_400_BAD_REQUEST,
        )

        # Replace storage object with readable PDF and retry
        (Path(self.temp_dir.name) / blank_resume.storage_key).write_bytes(_make_pdf_bytes())
        with (
            patch("apps.resumes.tasks.process_resume_task.delay") as mock_delay,
            self.captureOnCommitCallbacks(execute=True),
        ):
            retry_res = self.client.post(reverse("resume-retry", args=[blank_id]))
        self.assertEqual(retry_res.status_code, status.HTTP_202_ACCEPTED)
        mock_delay.assert_called_once_with(blank_id)
        self.assertEqual(process_resume_task(blank_id), "completed")

    @override_settings(
        SUPABASE_URL="https://example.supabase.co",
        SUPABASE_SERVICE_ROLE_KEY="test-service-key",
        SUPABASE_STORAGE_BUCKET="resumes-private",
    )
    def test_supabase_storage_backend_operations(self):
        storage = get_resume_storage()
        self.assertIsInstance(storage, SupabaseResumeStorage)

        mock_resp = MagicMock()
        mock_resp.__enter__.return_value = mock_resp
        mock_resp.read.return_value = json.dumps({"signedURL": "/object/sign/resumes-private/u/r.pdf?token=abc"}).encode()

        with patch("apps.resumes.storage.urllib.request.urlopen", return_value=mock_resp) as mock_open:
            storage.save("users/1/resumes/r.pdf", b"%PDF-1.4", "application/pdf")
            signed = storage.create_signed_url("users/1/resumes/r.pdf", expires_in=60)
            self.assertEqual(
                signed,
                "https://example.supabase.co/storage/v1/object/sign/resumes-private/u/r.pdf?token=abc",
            )
            storage.delete("users/1/resumes/r.pdf")
            self.assertEqual(mock_open.call_count, 3)

        # Enforce HTTPS, safe storage keys, bounded expiry, and trusted signed URL host
        with self.assertRaises(ResumeStorageError):
            SupabaseResumeStorage("http://example.supabase.co", "key", "bucket")
        with self.assertRaises(ResumeStorageError):
            storage.read("../other-bucket/secret.pdf")
        for bad_expiry in (0, -5, 301, True):
            with self.assertRaises(ResumeStorageError):
                storage.create_signed_url("users/1/resumes/r.pdf", expires_in=bad_expiry)

        bad_host_resp = MagicMock()
        bad_host_resp.__enter__.return_value = bad_host_resp
        bad_host_resp.read.return_value = json.dumps({"signedURL": "https://evil.example/steal"}).encode()
        with patch("apps.resumes.storage.urllib.request.urlopen", return_value=bad_host_resp):
            with self.assertRaises(ResumeStorageError):
                storage.create_signed_url("users/1/resumes/r.pdf", expires_in=60)

    def test_storage_and_deletion_consistency_on_failures(self):
        pdf_bytes = _make_pdf_bytes()

        # 1. DB failure during upload must clean up the pre-written file in storage
        self.client.force_authenticate(user=self.user_a)
        uploaded = SimpleUploadedFile("rollback.pdf", pdf_bytes, content_type="application/pdf")
        with (
            patch("apps.resumes.views.Resume.objects.create", side_effect=DatabaseError("db write failed")),
            self.assertRaises(DatabaseError),
        ):
            self.client.post(self.list_url, {"file": uploaded}, format="multipart")
        self.assertEqual(Resume.objects.count(), 0)
        leftover_files = [p for p in Path(self.temp_dir.name).rglob("*") if p.is_file()]
        self.assertEqual(leftover_files, [])

        # Upload and parse a valid resume for deletion consistency checks
        r_id = self._upload(self.user_a, "keep_or_delete.pdf", pdf_bytes, "application/pdf")[0].json()["id"]
        self.assertEqual(process_resume_task(r_id), "completed")
        stored_path = Path(self.temp_dir.name) / Resume.objects.get(pk=r_id).storage_key
        self.assertTrue(stored_path.is_file())

        # 2. DB failure during delete rolls back transaction and leaves file intact
        with (
            patch("apps.resumes.views.Resume.delete", side_effect=DatabaseError("db delete failed")),
            self.captureOnCommitCallbacks(execute=True),
            self.assertRaises(DatabaseError),
        ):
            self.client.delete(reverse("resume-detail", args=[r_id]))
        self.assertTrue(Resume.objects.filter(pk=r_id).exists())
        self.assertTrue(stored_path.is_file())

        # 3. Local OSError during delete wraps into ResumeStorageError and still deletes DB record cleanly
        with (
            patch("pathlib.Path.unlink", side_effect=PermissionError("locked")),
            self.assertLogs("apps.resumes.views", level="WARNING") as logs,
            self.captureOnCommitCallbacks(execute=True),
        ):
            del_res = self.client.delete(reverse("resume-detail", args=[r_id]))
        self.assertEqual(del_res.status_code, status.HTTP_204_NO_CONTENT)
        self.assertFalse(Resume.objects.filter(pk=r_id).exists())
        self.assertFalse(ResumeExtraction.objects.filter(resume_id=r_id).exists())
        self.assertTrue(any("Failed to delete stored file" in msg for msg in logs.output))
        if stored_path.exists():
            stored_path.unlink()

        # 4. Missing stored file for an existing record returns clean 404 on download
        r2_id = self._upload(self.user_a, "missing_blob.pdf", pdf_bytes, "application/pdf")[0].json()["id"]
        r2_path = Path(self.temp_dir.name) / Resume.objects.get(pk=r2_id).storage_key
        r2_path.unlink()
        dl_res = self.client.get(reverse("resume-download", args=[r2_id]))
        self.assertEqual(dl_res.status_code, status.HTTP_404_NOT_FOUND)

    def test_malicious_file_handling_and_limits(self):
        # 1. DOCX compression-ratio bomb rejected on upload and parser
        bomb_buf = io.BytesIO()
        with zipfile.ZipFile(bomb_buf, "w", compression=zipfile.ZIP_DEFLATED) as zf:
            zf.writestr("[Content_Types].xml", "<Types/>")
            zf.writestr("word/document.xml", "A" * 600_000)
        bomb_res, _ = self._upload(
            self.user_a,
            "ratio_bomb.docx",
            bomb_buf.getvalue(),
            "application/vnd.openxmlformats-officedocument.wordprocessingml.document",
        )
        self.assertEqual(bomb_res.status_code, status.HTTP_400_BAD_REQUEST)
        with self.assertRaises(ResumeExtractionError):
            extract_text(bomb_buf.getvalue(), "docx")

        # 2. DOCX exceeding 25 MB uncompressed cap rejected
        huge_buf = io.BytesIO()
        with zipfile.ZipFile(huge_buf, "w", compression=zipfile.ZIP_DEFLATED) as zf:
            zf.writestr("[Content_Types].xml", "<Types/>")
            zf.writestr("word/document.xml", b"0" * (26 * 1024 * 1024))
        huge_res, _ = self._upload(
            self.user_a,
            "huge.docx",
            huge_buf.getvalue(),
            "application/vnd.openxmlformats-officedocument.wordprocessingml.document",
        )
        self.assertEqual(huge_res.status_code, status.HTTP_400_BAD_REQUEST)

        # 3. DOCX with >1000 entries and traversal entry rejected
        many_buf = io.BytesIO()
        with zipfile.ZipFile(many_buf, "w", compression=zipfile.ZIP_DEFLATED) as zf:
            zf.writestr("[Content_Types].xml", "<Types/>")
            for idx in range(1005):
                zf.writestr(f"word/p{idx}.xml", "<w/>")
        many_res, _ = self._upload(
            self.user_a,
            "many.docx",
            many_buf.getvalue(),
            "application/vnd.openxmlformats-officedocument.wordprocessingml.document",
        )
        self.assertEqual(many_res.status_code, status.HTTP_400_BAD_REQUEST)

        trav_buf = io.BytesIO()
        with zipfile.ZipFile(trav_buf, "w") as zf:
            zf.writestr("[Content_Types].xml", "<Types/>")
            zf.writestr("word/document.xml", "<w/>")
            zf.writestr("../escape.xml", "bad")
        trav_res, _ = self._upload(
            self.user_a,
            "trav.docx",
            trav_buf.getvalue(),
            "application/vnd.openxmlformats-officedocument.wordprocessingml.document",
        )
        self.assertEqual(trav_res.status_code, status.HTTP_400_BAD_REQUEST)

        # 4. PDF exceeding 50 pages fails safely during processing
        doc_many = pymupdf.open()
        for idx in range(51):
            page = doc_many.new_page()
            page.insert_text((40, 40), f"Page {idx}", fontsize=10)
        many_pdf = doc_many.tobytes()
        doc_many.close()
        many_pdf_id = self._upload(self.user_a, "51pages.pdf", many_pdf, "application/pdf")[0].json()["id"]
        self.assertEqual(process_resume_task(many_pdf_id), "failed")
        self.assertIn("50 pages", Resume.objects.get(pk=many_pdf_id).processing_error)

        # 5. Encrypted PDF fails safely without exposing errors
        enc_doc = pymupdf.open()
        enc_doc.new_page().insert_text((40, 40), "Secret", fontsize=10)
        enc_pdf = enc_doc.tobytes(encryption=pymupdf.PDF_ENCRYPT_AES_256, user_pw="secret", owner_pw="owner")
        enc_doc.close()
        enc_id = self._upload(self.user_a, "locked.pdf", enc_pdf, "application/pdf")[0].json()["id"]
        self.assertEqual(process_resume_task(enc_id), "failed")
        self.assertIn("Encrypted", Resume.objects.get(pk=enc_id).processing_error)

        # 6. Extracted text exceeding MAX_EXTRACTED_TEXT_CHARS fails safely
        dense_doc = pymupdf.open()
        for _ in range(25):
            dense_doc.new_page().insert_textbox((20, 20, 575, 820), "Word " * 2500, fontsize=5)
        dense_pdf = dense_doc.tobytes()
        dense_doc.close()
        dense_id = self._upload(self.user_a, "dense.pdf", dense_pdf, "application/pdf")[0].json()["id"]
        self.assertEqual(process_resume_task(dense_id), "failed")
        self.assertIn("maximum supported size", Resume.objects.get(pk=dense_id).processing_error)

        # 7. SoftTimeLimitExceeded marks resume failed safely
        timeout_id = self._upload(self.user_a, "slow.pdf", _make_pdf_bytes(), "application/pdf")[0].json()["id"]
        with patch("apps.resumes.tasks.extract_text", side_effect=SoftTimeLimitExceeded()):
            self.assertEqual(process_resume_task(timeout_id), "failed")
        self.assertEqual(Resume.objects.get(pk=timeout_id).processing_error, "Resume processing timed out.")

    def test_confirmation_cannot_bypass_selection_with_overwrite_existing(self):
        # Empty confirmation with overwrite_existing=True cannot create a profile or bypass full_name requirement
        resume_id = self._upload(self.user_a, "jane.pdf", _make_pdf_bytes(), "application/pdf")[0].json()["id"]
        self.assertEqual(process_resume_task(resume_id), "completed")

        no_profile_res = self.client.post(
            reverse("resume-confirm-profile", args=[resume_id]),
            {"personal_fields": [], "sections": ["technical_skills"], "overwrite_existing": True},
            format="json",
        )
        self.assertEqual(no_profile_res.status_code, status.HTTP_400_BAD_REQUEST)
        self.assertFalse(CandidateProfile.objects.filter(user=self.user_a).exists())

        # Create complete existing profile and related items
        profile = CandidateProfile.objects.create(
            user=self.user_a,
            full_name="Existing Candidate",
            phone="+91 9000000001",
            contact_email="existing@example.com",
            city="Mumbai",
            linkedin_url="https://linkedin.com/in/existing",
            github_url="https://github.com/existing",
            summary="Existing verified summary",
        )
        Skill.objects.create(profile=profile, name="Rust", category=Skill.CATEGORY_TECHNICAL)
        Education.objects.create(profile=profile, institution="Existing Univ", degree="B.Sc")
        Experience.objects.create(profile=profile, company_name="Existing Co", role_title="Senior Dev")

        # overwrite_existing=True with empty field/section selection changes NOTHING
        noop_res = self.client.post(
            reverse("resume-confirm-profile", args=[resume_id]),
            {"overwrite_existing": True},
            format="json",
        )
        self.assertEqual(noop_res.status_code, status.HTTP_200_OK)
        self.assertEqual(noop_res.json()["updated_fields"], [])
        self.assertEqual(noop_res.json()["added_counts"], {})

        # Selecting ONLY city and projects with overwrite_existing=True leaves all unselected fields/sections intact
        selective_res = self.client.post(
            reverse("resume-confirm-profile", args=[resume_id]),
            {"personal_fields": ["city"], "sections": ["projects"], "overwrite_existing": True},
            format="json",
        )
        self.assertEqual(selective_res.status_code, status.HTTP_200_OK)
        self.assertEqual(selective_res.json()["updated_fields"], ["city"])
        profile.refresh_from_db()
        self.assertEqual(profile.city, "Bengaluru, India")
        self.assertEqual(profile.full_name, "Existing Candidate")
        self.assertEqual(profile.phone, "+91 9000000001")
        self.assertEqual(profile.contact_email, "existing@example.com")
        self.assertEqual(profile.linkedin_url, "https://linkedin.com/in/existing")
        self.assertEqual(profile.github_url, "https://github.com/existing")
        self.assertEqual(profile.summary, "Existing verified summary")
        self.assertEqual(list(Skill.objects.filter(profile=profile).values_list("name", flat=True)), ["Rust"])
        self.assertEqual(Education.objects.filter(profile=profile).count(), 1)
        self.assertEqual(Experience.objects.filter(profile=profile).count(), 1)
        self.assertEqual(Project.objects.filter(profile=profile).count(), 1)


def _valid_resume_intelligence_payload() -> dict:
    return {
        "explicit_findings": {
            "technical_skills": {
                "programming_languages": [{"name": "Python", "evidence": "Backend engineer focused on Python"}],
                "frameworks_libraries": [{"name": "Django", "evidence": "Built REST APIs with Django"}],
                "databases": [{"name": "PostgreSQL", "evidence": "Django and PostgreSQL"}],
                "tools_technologies": [{"name": "Celery", "evidence": "Redis, Celery"}],
                "other_skills": [],
            },
            "work_experience": [
                {
                    "company": "Acme Cloud",
                    "role": "Backend Lead",
                    "duration": "Jun 2023 - Present",
                    "responsibilities": ["Built REST APIs with Django and PostgreSQL."],
                    "achievements": [],
                    "evidence": "Software Engineer at Acme Cloud | Jun 2023 - Present",
                }
            ],
            "internships": [
                {
                    "company": "Beta Systems",
                    "role": "Backend Intern",
                    "duration": "Jan 2023 - May 2023",
                    "responsibilities": ["Automated PDF extraction pipelines."],
                    "evidence": "Backend Intern | Beta Systems | Jan 2023 - May 2023",
                }
            ],
            "education": [
                {
                    "institution": "Pune Institute of Technology",
                    "degree": "B.Tech",
                    "field_of_study": "Computer Science",
                    "duration": "Aug 2019 - May 2023",
                    "evidence": "B.Tech in Computer Science | Pune Institute of Technology",
                }
            ],
            "academic_projects": [],
            "professional_projects": [
                {
                    "title": "HireFlow",
                    "tech_stack": ["Python", "Django", "Celery"],
                    "summary": "Automated job matching and resume library backend.",
                    "evidence": "HireFlow | Python, Django, Celery",
                }
            ],
            "certifications": [
                {"name": "AWS Certified Developer", "issuer": "Amazon Web Services", "evidence": "AWS Certified Developer"}
            ],
            "responsibilities_overview": ["Design backend APIs and background tasks"],
            "domain_knowledge": ["Distributed task queues"],
            "achievements": [],
            "experience_indicators": {
                "stated_experience": "Since Jun 2023",
                "inferred_level": "junior",
                "evidence": "Jun 2023 - Present",
            },
        },
        "ai_observations": {
            "professional_summary": "Backend-oriented engineer experienced with Python, Django, PostgreSQL, and Celery.",
            "technical_strengths": [
                {"strength": "Async backend workflows", "basis": "explicit", "evidence": "Redis, Celery"}
            ],
            "experience_summary": "Industry backend engineering experience plus prior internship.",
            "project_summary": "Built HireFlow distributed resume platform.",
            "education_summary": "B.Tech in Computer Science.",
            "potential_skill_gaps": ["Automated cloud deployment details not specified"],
            "missing_or_unclear_info": ["Measurable impact metrics on REST APIs"],
            "improvement_areas": ["Quantify performance or latency metrics under Acme Cloud"],
            "completeness_assessment": {"level": "high", "notes": "Covers education, skills, internship, and work history."},
        },
        "confirmation_needed": [
            {"item": "Acme Cloud exact role title", "section": "experience", "reason": "Verify official title before adding to profile"}
        ],
    }


@override_settings(GEMINI_API_KEY="AIzaTestKeyForResumesUnitSuite1234567", GROQ_API_KEY="")
class ResumeIntelligenceTests(APITestCase):
    def setUp(self):
        self.temp_dir = tempfile.TemporaryDirectory()
        self.override = override_settings(PRIVATE_STORAGE_ROOT=Path(self.temp_dir.name))
        self.override.enable()

        self.user_a = User.objects.create_user(email="intel.a@example.com", password="StrongPassword!1", is_email_verified=True)
        self.user_b = User.objects.create_user(email="intel.b@example.com", password="StrongPassword!2", is_email_verified=True)
        self.list_url = reverse("resume-list-create")

    def tearDown(self):
        self.override.disable()
        self.temp_dir.cleanup()

    def _upload_and_parse(self, user, text: str = SAMPLE_RESUME_TEXT) -> str:
        self.client.force_authenticate(user=user)
        uploaded = SimpleUploadedFile("resume.pdf", _make_pdf_bytes(text), content_type="application/pdf")
        with patch("apps.resumes.tasks.process_resume_task.delay"), self.captureOnCommitCallbacks(execute=True):
            res = self.client.post(self.list_url, {"file": uploaded}, format="multipart")
        self.assertEqual(res.status_code, status.HTTP_201_CREATED)
        resume_id = res.json()["id"]
        self.assertEqual(process_resume_task(resume_id), "completed")
        return resume_id

    def test_pii_redaction_strips_contact_fields_before_ai(self):
        resume_id = self._upload_and_parse(self.user_a)
        extraction = ResumeExtraction.objects.get(resume_id=resume_id)
        redacted = redact_resume_pii(extraction.raw_text, extraction=extraction)
        self.assertNotIn("jane.doe@example.com", redacted)
        self.assertNotIn("9876543210", redacted)
        self.assertNotIn("linkedin.com/in/janedoe", redacted.lower())
        self.assertNotIn("github.com/janedoe", redacted.lower())
        self.assertNotIn("Jane Doe", redacted)
        self.assertIn("[REDACTED_EMAIL]", redacted)
        self.assertIn("[REDACTED_PHONE]", redacted)

    def test_analysis_requires_completed_non_empty_extraction_and_user_isolation(self):
        # Pending resume rejected
        self.client.force_authenticate(user=self.user_a)
        uploaded = SimpleUploadedFile("pending.pdf", _make_pdf_bytes(), content_type="application/pdf")
        with patch("apps.resumes.tasks.process_resume_task.delay"), self.captureOnCommitCallbacks(execute=True):
            pending_id = self.client.post(self.list_url, {"file": uploaded}, format="multipart").json()["id"]

        res_pending = self.client.post(reverse("resume-analysis", args=[pending_id]), {}, format="json")
        self.assertEqual(res_pending.status_code, status.HTTP_400_BAD_REQUEST)

        # Completed resume with too-short raw text rejected cleanly
        short_id = self._upload_and_parse(self.user_a, text="Too short.")
        res_short = self.client.post(reverse("resume-analysis", args=[short_id]), {}, format="json")
        self.assertEqual(res_short.status_code, status.HTTP_400_BAD_REQUEST)

        # Cross-user isolation enforced
        valid_id = self._upload_and_parse(self.user_a)
        self.client.force_authenticate(user=self.user_b)
        self.assertEqual(self.client.get(reverse("resume-analysis", args=[valid_id])).status_code, status.HTTP_404_NOT_FOUND)
        self.assertEqual(self.client.post(reverse("resume-analysis", args=[valid_id]), {}, format="json").status_code, status.HTTP_404_NOT_FOUND)

    def test_resume_intelligence_workflow_profile_comparison_dedup_and_stale_invalidation(self):
        profile = CandidateProfile.objects.create(
            user=self.user_a,
            full_name="Jane Doe",
            contact_email="verified.different@example.com",
        )
        Skill.objects.create(profile=profile, name="Python", category=Skill.CATEGORY_TECHNICAL)
        Skill.objects.create(profile=profile, name="Go", category=Skill.CATEGORY_TECHNICAL)
        Experience.objects.create(profile=profile, company_name="Acme Cloud", role_title="Software Engineer")

        resume_id = self._upload_and_parse(self.user_a)
        analysis_url = reverse("resume-analysis", args=[resume_id])

        # Trigger analysis queues once
        with patch("apps.resumes.tasks.analyze_resume_task.delay") as mock_delay, self.captureOnCommitCallbacks(execute=True):
            start_res = self.client.post(analysis_url, {}, format="json")
        self.assertEqual(start_res.status_code, status.HTTP_202_ACCEPTED)
        intel_id = start_res.json()["id"]
        mock_delay.assert_called_once_with(intel_id, force=False)

        # Duplicate click while pending skips re-queueing
        with patch("apps.resumes.tasks.analyze_resume_task.delay") as dup_delay, self.captureOnCommitCallbacks(execute=True):
            dup_res = self.client.post(analysis_url, {}, format="json")
        self.assertEqual(dup_res.status_code, status.HTTP_202_ACCEPTED)
        dup_delay.assert_not_called()

        captured_prompts = []

        def fake_generate(req):
            captured_prompts.append(req.user_prompt)
            return AIProviderResult(
                provider="gemini",
                model_id="gemini-3.5-flash-lite",
                raw_text=json.dumps(_valid_resume_intelligence_payload()),
                input_tokens=300,
                output_tokens=220,
                total_tokens=520,
            )

        with patch("apps.ai.providers.GeminiProvider.generate", side_effect=fake_generate):
            self.assertEqual(analyze_resume_task(intel_id), "completed")

        # Verify PII never leaked into AI prompt and verified profile remained untouched
        self.assertNotIn("jane.doe@example.com", captured_prompts[0])
        profile.refresh_from_db()
        self.assertEqual(profile.contact_email, "verified.different@example.com")
        self.assertEqual(list(Skill.objects.filter(profile=profile).values_list("name", flat=True)), ["Go", "Python"])

        get_res = self.client.get(analysis_url)
        self.assertEqual(get_res.status_code, status.HTTP_200_OK)
        body = get_res.json()
        self.assertEqual(body["status"], ResumeIntelligence.STATUS_COMPLETED)
        self.assertFalse(body["is_stale"])

        cmp_data = body["profile_comparison"]
        self.assertTrue(cmp_data["has_verified_profile"])
        self.assertTrue(any(m["item"] == "Python" for m in cmp_data["matching"]))
        self.assertTrue(any(m["item"] == "Django" for m in cmp_data["in_resume_missing_from_profile"]))
        self.assertTrue(any(m["item"] == "Go" for m in cmp_data["in_profile_absent_from_resume"]))
        self.assertTrue(any("Acme Cloud" in c["field"] for c in cmp_data["conflicts"]))
        self.assertTrue(any(c["field"] == "contact_email" for c in cmp_data["conflicts"]))

        extraction = ResumeExtraction.objects.get(resume_id=resume_id)
        extraction.uncertain_fields = [{"field": "location", "reason": "Verify city/country."}]
        extraction.save(update_fields=["uncertain_fields"])
        clarify_items = self.client.get(analysis_url).json()["profile_comparison"]["requires_clarification"]
        self.assertTrue(any(c["section"] == "extraction" and c["item"] == "location" for c in clarify_items))
        self.assertFalse(any("{'field':" in c["item"] for c in clarify_items))

        # Completed non-stale repeated POST reuses existing analysis
        with patch("apps.resumes.tasks.analyze_resume_task.delay") as no_delay, self.captureOnCommitCallbacks(execute=True):
            reuse_res = self.client.post(analysis_url, {}, format="json")
        self.assertEqual(reuse_res.status_code, status.HTTP_200_OK)
        no_delay.assert_not_called()

        # Simulated resume content change marks analysis stale and forces new run on POST
        extraction = ResumeExtraction.objects.get(resume_id=resume_id)
        extraction.raw_text = extraction.raw_text + "\nAdded Kafka and Terraform experience."
        extraction.save(update_fields=["raw_text"])

        stale_get = self.client.get(analysis_url)
        self.assertTrue(stale_get.json()["is_stale"])
        self.assertEqual(stale_get.json()["status"], ResumeIntelligence.STATUS_STALE)
        self.assertEqual(stale_get.json()["analysis_data"], {})
        self.assertIsNone(stale_get.json()["profile_comparison"])

        with patch("apps.resumes.tasks.analyze_resume_task.delay") as stale_delay, self.captureOnCommitCallbacks(execute=True):
            retrigger = self.client.post(analysis_url, {}, format="json")
        self.assertEqual(retrigger.status_code, status.HTTP_202_ACCEPTED)
        stale_delay.assert_called_once_with(intel_id, force=True)

    def test_malformed_ai_response_and_timeout_fail_safely_and_allow_refresh(self):
        resume_id = self._upload_and_parse(self.user_a)
        analysis_url = reverse("resume-analysis", args=[resume_id])

        with patch("apps.resumes.tasks.analyze_resume_task.delay"), self.captureOnCommitCallbacks(execute=True):
            intel_id = self.client.post(analysis_url, {}, format="json").json()["id"]

        with patch(
            "apps.ai.providers.GeminiProvider.generate",
            return_value=AIProviderResult(
                provider="gemini",
                model_id="gemini-3.5-flash-lite",
                raw_text='{"explicit_findings": {}}',
            ),
        ):
            self.assertEqual(analyze_resume_task(intel_id), "failed")

        failed = ResumeIntelligence.objects.get(pk=intel_id)
        self.assertEqual(failed.status, ResumeIntelligence.STATUS_FAILED)
        self.assertIn("missed required fields", failed.error_message)

        with patch("apps.resumes.tasks.run_resume_intelligence", side_effect=SoftTimeLimitExceeded()):
            self.assertEqual(analyze_resume_task(intel_id), "failed")
        failed.refresh_from_db()
        self.assertIn("timed out", failed.error_message)

        with patch("apps.resumes.tasks.analyze_resume_task.delay") as retry_delay, self.captureOnCommitCallbacks(execute=True):
            refresh_res = self.client.post(analysis_url, {"refresh": True}, format="json")
        self.assertEqual(refresh_res.status_code, status.HTTP_202_ACCEPTED)
        retry_delay.assert_called_once_with(intel_id, force=True)

    def test_fabricated_evidence_and_ungrounded_skills_removed_and_flagged(self):
        resume_id = self._upload_and_parse(self.user_a)
        analysis_url = reverse("resume-analysis", args=[resume_id])

        with patch("apps.resumes.tasks.analyze_resume_task.delay"), self.captureOnCommitCallbacks(execute=True):
            intel_id = self.client.post(analysis_url, {}, format="json").json()["id"]

        payload = _valid_resume_intelligence_payload()
        # Python exists in text, but quote is fabricated; Rust & quote are both fabricated.
        payload["explicit_findings"]["technical_skills"]["programming_languages"] = [
            {"name": "Python", "evidence": "Led 200 NASA Python kernel developers"},
            {"name": "Rust", "evidence": "Architected 10 years of Rust telemetry services"},
        ]
        payload["ai_observations"]["technical_strengths"] = [
            {"strength": "Distributed queues", "basis": "explicit", "evidence": "Completely invented non-existent quote"}
        ]

        with patch(
            "apps.ai.providers.GeminiProvider.generate",
            return_value=AIProviderResult(
                provider="gemini",
                model_id="gemini-3.5-flash-lite",
                raw_text=json.dumps(payload),
            ),
        ):
            self.assertEqual(analyze_resume_task(intel_id), "completed")

        res = self.client.get(analysis_url).json()
        langs = res["analysis_data"]["explicit_findings"]["technical_skills"]["programming_languages"]
        self.assertEqual([item["name"] for item in langs], ["Python"])
        self.assertEqual(langs[0]["evidence"], "")
        self.assertEqual(res["analysis_data"]["ai_observations"]["technical_strengths"][0]["evidence"], "")
        self.assertGreaterEqual(len(res["analysis_data"]["evidence_warnings"]), 3)
        self.assertTrue(any(c["item"] == "Rust" for c in res["analysis_data"]["confirmation_needed"]))

    def test_reprocessing_resume_invalidates_previous_analysis_and_celery_reliability(self):
        resume_id = self._upload_and_parse(self.user_a)
        analysis_url = reverse("resume-analysis", args=[resume_id])

        with patch("apps.resumes.tasks.analyze_resume_task.delay"), self.captureOnCommitCallbacks(execute=True):
            intel_id = self.client.post(analysis_url, {}, format="json").json()["id"]

        with patch(
            "apps.ai.providers.GeminiProvider.generate",
            return_value=AIProviderResult(
                provider="gemini",
                model_id="gemini-3.5-flash-lite",
                raw_text=json.dumps(_valid_resume_intelligence_payload()),
            ),
        ):
            self.assertEqual(analyze_resume_task(intel_id), "completed")

        # Update stored resume PDF and reprocess via process_resume_task -> previous intelligence marked stale
        resume = Resume.objects.get(pk=resume_id)
        updated_text = SAMPLE_RESUME_TEXT + "\nCertifications Update\nKubernetes Administrator (CKA)\n"
        get_resume_storage(resume.storage_backend).save(resume.storage_key, _make_pdf_bytes(updated_text), "application/pdf")
        Resume.objects.filter(pk=resume_id).update(processing_status=Resume.STATUS_FAILED)
        with patch("apps.resumes.tasks.process_resume_task.delay"), self.captureOnCommitCallbacks(execute=True):
            retry_proc = self.client.post(reverse("resume-retry", args=[resume_id]))
        self.assertEqual(retry_proc.status_code, status.HTTP_202_ACCEPTED)
        self.assertEqual(process_resume_task(resume_id), "completed")

        intel = ResumeIntelligence.objects.get(pk=intel_id)
        self.assertEqual(intel.status, ResumeIntelligence.STATUS_STALE)
        self.assertEqual(intel.analysis_data, {})
        get_stale = self.client.get(analysis_url).json()
        self.assertEqual(get_stale["status"], ResumeIntelligence.STATUS_STALE)
        self.assertTrue(get_stale["is_stale"])
        self.assertEqual(get_stale["analysis_data"], {})

        # Celery reliability: recent active processing skips duplicate execution
        ResumeIntelligence.objects.filter(pk=intel_id).update(status=ResumeIntelligence.STATUS_PROCESSING, updated_at=timezone.now())
        self.assertEqual(analyze_resume_task(intel_id), "skipped")

        # Transient DB error transitions back to pending before calling retry()
        ResumeIntelligence.objects.filter(pk=intel_id).update(status=ResumeIntelligence.STATUS_PENDING, updated_at=timezone.now())
        with (
            patch("apps.resumes.tasks.run_resume_intelligence", side_effect=OperationalError("db blip")),
            patch.object(analyze_resume_task, "retry", side_effect=RuntimeError("retried")) as mock_retry,
        ):
            with self.assertRaisesRegex(RuntimeError, "retried"):
                analyze_resume_task(intel_id)
        mock_retry.assert_called_once()
        intel.refresh_from_db()
        self.assertEqual(intel.status, ResumeIntelligence.STATUS_PENDING)

        # Stuck processing older than STALE_TASK_SECONDS is reclaimed cleanly via task or API
        ResumeIntelligence.objects.filter(pk=intel_id).update(status=ResumeIntelligence.STATUS_PROCESSING)
        ResumeIntelligence.objects.filter(pk=intel_id).update(updated_at=timezone.now() - timedelta(seconds=180))
        with patch("apps.resumes.tasks.analyze_resume_task.delay") as reclaim_delay, self.captureOnCommitCallbacks(execute=True):
            reclaim_res = self.client.post(analysis_url, {}, format="json")
        self.assertEqual(reclaim_res.status_code, status.HTTP_202_ACCEPTED)
        reclaim_delay.assert_called_once_with(intel_id, force=True)

    def test_candidate_profile_confirmation_blocks_unintended_overwrites(self):
        profile = CandidateProfile.objects.create(
            user=self.user_a,
            full_name="Verified Jane",
            city="Mumbai",
            summary="Verified manual summary.",
        )
        Skill.objects.create(profile=profile, name="Rust", category=Skill.CATEGORY_TECHNICAL)
        resume_id = self._upload_and_parse(self.user_a)

        # AI analysis + PATCH extraction must leave CandidateProfile untouched
        with patch("apps.resumes.tasks.analyze_resume_task.delay"), self.captureOnCommitCallbacks(execute=True):
            intel_id = self.client.post(reverse("resume-analysis", args=[resume_id]), {}, format="json").json()["id"]
        with patch(
            "apps.ai.providers.GeminiProvider.generate",
            return_value=AIProviderResult(
                provider="gemini",
                model_id="gemini-3.5-flash-lite",
                raw_text=json.dumps(_valid_resume_intelligence_payload()),
            ),
        ):
            self.assertEqual(analyze_resume_task(intel_id), "completed")

        patch_res = self.client.patch(
            reverse("resume-extraction", args=[resume_id]),
            {"reviewed_data": {"personal": {"city": "Delhi", "full_name": "Edited Jane"}, "summary": "New summary"}},
            format="json",
        )
        self.assertEqual(patch_res.status_code, status.HTTP_200_OK)

        profile.refresh_from_db()
        self.assertEqual(profile.full_name, "Verified Jane")
        self.assertEqual(profile.city, "Mumbai")
        self.assertEqual(profile.summary, "Verified manual summary.")
        self.assertEqual(list(Skill.objects.filter(profile=profile).values_list("name", flat=True)), ["Rust"])

        # Attempting to confirm non-existent/invalid fields fails 400
        bad_confirm = self.client.post(
            reverse("resume-confirm-profile", args=[resume_id]),
            {"personal_fields": ["source"], "sections": [], "overwrite_existing": True},
            format="json",
        )
        self.assertEqual(bad_confirm.status_code, status.HTTP_400_BAD_REQUEST)

        # Confirming city WITHOUT overwrite_existing leaves verified "Mumbai" intact
        no_overwrite = self.client.post(
            reverse("resume-confirm-profile", args=[resume_id]),
            {"personal_fields": ["city"], "sections": [], "overwrite_existing": False},
            format="json",
        )
        self.assertEqual(no_overwrite.status_code, status.HTTP_200_OK)
        self.assertEqual(no_overwrite.json()["skipped_existing"], ["city"])
        profile.refresh_from_db()
        self.assertEqual(profile.city, "Mumbai")


class Phase12ResumeHardeningTests(APITestCase):
    def setUp(self):
        self.user = get_user_model().objects.create_user(
            email="p12.resume@example.com",
            password="StrongPassword!1",
            is_email_verified=True,
        )
        self.client.force_authenticate(user=self.user)

    def test_reviewed_data_validation_year0_date_and_expanded_pii_redaction(self):
        from .parser import _parse_single_date

        self.assertIsNone(_parse_single_date("0000-01"))
        self.assertIsNone(_parse_single_date("99999-12"))

        profile = CandidateProfile.objects.create(
            user=self.user,
            full_name="Aayush Bhakare",
            contact_email="p12.profile.email@example.com",
            phone="+919876543210",
            city="Mumbai",
        )
        redacted = redact_resume_pii(
            "Aayush Bhakare\np12.resume@example.com\np12.profile.email@example.com\n"
            "City: Mumbai Phone: +919876543210\nBuilt Python Django REST APIs.",
            user=self.user,
            profile=profile,
        )
        self.assertNotIn("Aayush", redacted)
        self.assertNotIn("Bhakare", redacted)
        self.assertNotIn("p12.resume@example.com", redacted)
        self.assertNotIn("p12.profile.email@example.com", redacted)
        self.assertNotIn("9876543210", redacted)
        self.assertIn("Python Django REST APIs", redacted)

        resume = Resume.objects.create(
            user=self.user,
            title="Test Resume",
            original_filename="test.pdf",
            file_format="pdf",
            file_size=128,
            storage_backend="local",
            storage_key="users/test/test.pdf",
            processing_status=Resume.STATUS_COMPLETED,
        )
        ResumeExtraction.objects.create(resume=resume, extracted_data={}, reviewed_data={})

        # Non-dict / oversized / invalid nested reviewed_data payloads fail 400 cleanly
        bad_patch = self.client.patch(
            reverse("resume-extraction", args=[resume.id]),
            {"reviewed_data": {"personal": ["not-a-dict"], "skills": "not-a-list"}},
            format="json",
        )
        self.assertEqual(bad_patch.status_code, status.HTTP_400_BAD_REQUEST)

        bad_section = self.client.patch(
            reverse("resume-extraction", args=[resume.id]),
            {"reviewed_data": {"experience": [{"company": 123}], "unknown_key": "x"}},
            format="json",
        )
        self.assertEqual(bad_section.status_code, status.HTTP_400_BAD_REQUEST)


