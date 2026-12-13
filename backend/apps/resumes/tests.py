import io
import json
import tempfile
import zipfile
from pathlib import Path
from unittest.mock import MagicMock, patch

import docx
import pymupdf
from django.contrib.auth import get_user_model
from django.core.files.uploadedfile import SimpleUploadedFile
from django.test import override_settings
from django.urls import reverse
from rest_framework import status
from rest_framework.exceptions import ValidationError
from rest_framework.test import APITestCase

from apps.candidates.models import CandidateProfile, Certification, Education, Experience, Internship, Language, Project, Skill

from .models import Resume, ResumeExtraction
from .storage import LocalResumeStorage, ResumeStorageError, SupabaseResumeStorage, get_resume_storage
from .tasks import process_resume_task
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
