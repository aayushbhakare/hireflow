from datetime import date
import io
import json
import tempfile
from unittest.mock import patch

from celery.exceptions import SoftTimeLimitExceeded
from docx import Document
import pymupdf
from django.contrib.auth import get_user_model
from django.core.cache import cache
from django.db import OperationalError
from django.test import override_settings
from django.urls import URLPattern, URLResolver, get_resolver, reverse
from rest_framework import status
from rest_framework.test import APITestCase

from apps.ai.types import AIPermanentError, AIProviderResult
from apps.candidates.models import (
    CandidateProfile,
    Certification,
    Education,
    Experience,
    Project,
    Skill,
)
from apps.portals.models import PortalConnection
from apps.portals.resume_state import confirm_portal_resume_state
from apps.preferences.models import JobPreference
from apps.resumes.models import Resume, ResumeExtraction

from .models import (
    ApplicationAnswer,
    ApplicationPreparation,
    CanonicalJob,
    JobDescriptionAnalysis,
    JobEvaluation,
    ResumeRecommendation,
    TailoredResume,
)
from .preparation import (
    compute_preparation_readiness,
    request_application_preparation,
    run_application_preparation,
)
from .resume_recommendation import (
    RECOMMENDATION_FACTOR_WEIGHTS,
    request_resume_recommendation,
    run_resume_recommendation,
)
from .resume_tailoring import run_resume_tailoring
from .tasks import prepare_application_task, recommend_resume_task, regenerate_answer_task, tailor_resume_task

User = get_user_model()


def _create_verified_profile(user, *, city: str = "Bengaluru", phone: str = "+919999990001") -> CandidateProfile:
    profile = CandidateProfile.objects.create(
        user=user,
        full_name="Aayush Engineer",
        headline="Senior Backend Engineer",
        summary="Backend software developer specializing in scalable Python, Django, and PostgreSQL services.",
        phone=phone,
        contact_email="aayush.verified@example.com",
        city=city,
        state="Karnataka",
        country="India",
        linkedin_url="https://www.linkedin.com/in/aayush-test",
        github_url="https://github.com/aayush-test",
    )
    for sk in ("Python", "Django", "PostgreSQL", "Docker", "React", "TypeScript"):
        Skill.objects.create(profile=profile, name=sk, category=Skill.CATEGORY_TECHNICAL, proficiency="advanced")
    Education.objects.create(
        profile=profile,
        institution="National Institute of Technology",
        degree="B.Tech",
        field_of_study="Computer Science",
        start_date=date(2016, 7, 1),
        end_date=date(2020, 5, 30),
    )
    Experience.objects.create(
        profile=profile,
        company_name="FinScale Corp",
        role_title="Senior Backend Developer",
        start_date=date(2021, 1, 1),
        is_current=True,
        description="Built Python Django REST APIs and PostgreSQL microservices handling production traffic.",
    )
    Project.objects.create(
        profile=profile,
        title="HireFlow Automation Engine",
        role="Creator",
        tech_stack=["Python", "Django", "PostgreSQL", "Playwright"],
        description="Designed deterministic matching pipelines and job analysis tools.",
    )
    Certification.objects.create(
        profile=profile,
        name="AWS Solutions Architect Associate",
        issuing_organization="AWS",
        does_not_expire=True,
    )
    JobPreference.objects.create(
        user=user,
        target_roles=["Senior Backend Engineer", "Full Stack Developer"],
        salary_min=2000000,
        salary_max=3500000,
        salary_currency="INR",
        notice_period_days=30,
        preferred_locations=["Bengaluru"],
    )
    return profile


def _create_resume(
    user,
    *,
    title: str,
    raw_text: str,
    skills: list[str],
    projects: list[dict] | None = None,
    experience: list[dict] | None = None,
    education: list[dict] | None = None,
    reviewed_personal: dict | None = None,
    processing_status: str = Resume.STATUS_COMPLETED,
    is_preferred: bool = False,
    is_user_reviewed: bool = True,
) -> Resume:
    res = Resume.objects.create(
        user=user,
        title=title,
        original_filename=f"{title.lower().replace(' ', '_')}.pdf",
        file_format=Resume.FORMAT_PDF,
        file_size=2048,
        storage_backend=Resume.STORAGE_LOCAL,
        storage_key=f"users/{user.id}/resumes/{title.lower().replace(' ', '_')}.pdf",
        processing_status=processing_status,
        is_preferred=is_preferred,
    )
    if processing_status == Resume.STATUS_COMPLETED and raw_text:
        reviewed_data = {
            "personal": reviewed_personal or {"full_name": "Aayush Engineer", "phone": "+919999990001"},
            "summary": raw_text[:180],
            "technical_skills": [{"name": s} for s in skills],
            "experience": experience or [],
            "projects": projects or [],
            "education": education or [{"degree": "B.Tech", "field_of_study": "Computer Science", "institution": "NIT"}],
            "certifications": [],
        }
        ResumeExtraction.objects.create(
            resume=res,
            raw_text=raw_text,
            extracted_data=reviewed_data,
            reviewed_data=reviewed_data,
            is_user_reviewed=is_user_reviewed,
            confirmed_sections=["technical_skills", "education"] if is_user_reviewed else [],
        )
    return res


def _create_job(
    user,
    *,
    title: str,
    company: str = "Acme Cloud",
    location: str = "Mumbai",
    primary_source: str = "greenhouse",
    destination_type: str = CanonicalJob.DEST_EXTERNAL_ATS,
    destination_source: str = "greenhouse",
    destination_connector: str = "greenhouse",
    required_skills: list[str] | None = None,
    min_exp: float | None = 2.0,
    description: str | None = None,
) -> CanonicalJob:
    skills = required_skills or ["Python", "Django", "PostgreSQL"]
    desc = description or (
        f"We are hiring a {title} to build APIs and scalable services. "
        f"Mandatory required skills: {', '.join(skills)}. Requires B.Tech in Computer Science and 2+ years experience."
    )
    analysis = JobDescriptionAnalysis.objects.create(
        user=user,
        source_type=JobDescriptionAnalysis.SOURCE_PASTED,
        raw_description=desc,
        description_hash=f"hash_{title.lower().replace(' ', '_')}_{location.lower()}",
        status=JobDescriptionAnalysis.STATUS_COMPLETED,
        title_hint=title,
        company_hint=company,
        structured_data={
            "job_info": {
                "job_title": title,
                "company_name": company,
                "description_summary": desc,
                "location": location,
                "salary_range": {"text": "2500000 - 3500000 INR per year", "status": "stated", "evidence": ""},
                "employment_type": {"value": "full_time", "evidence": "full-time"},
                "work_arrangement": {"value": "hybrid", "evidence": "hybrid"},
                "experience_requirement": {"summary": "2+ years experience", "classification": "mandatory", "evidence": "2+ years"},
                "education_requirements": [{"requirement": "Bachelor degree in Computer Science", "classification": "mandatory", "evidence": "Computer Science"}],
            },
            "technical_requirements": {
                "programming_languages": [{"name": skills[0], "classification": "mandatory", "evidence": skills[0]}] if skills else [],
                "frameworks": [{"name": sk, "classification": "mandatory", "evidence": sk} for sk in skills[1:2]],
                "databases": [{"name": sk, "classification": "mandatory", "evidence": sk} for sk in skills[2:3]],
                "tools": [],
                "required_skills": [{"name": sk, "evidence": sk} for sk in skills],
                "preferred_skills": [],
            },
            "other_requirements": {
                "responsibilities": [{"text": f"Build scalable services for {title}", "classification": "mandatory", "evidence": "scalable services"}],
                "required_qualifications": [],
                "preferred_qualifications": [],
                "certifications": [],
                "domain_industry": "SaaS",
                "seniority_level": "senior",
                "additional_conditions": [],
            },
            "unknown_fields": [],
        },
    )
    return CanonicalJob.objects.create(
        user=user,
        analysis=analysis,
        dedup_fingerprint=f"fp_{title.lower().replace(' ', '_')}_{location.lower()}_{company.lower()}",
        title=title,
        company_name=company,
        description=desc,
        description_status=CanonicalJob.DESCRIPTION_AVAILABLE,
        description_hash=analysis.description_hash,
        employment_type="full_time",
        seniority="senior",
        min_experience_years=min_exp,
        work_arrangement="hybrid",
        location=location,
        industry="SaaS",
        salary_min=2500000,
        salary_max=3500000,
        salary_currency="INR",
        required_skills=skills,
        primary_source=primary_source,
        canonical_url=f"https://boards.greenhouse.io/acme/jobs/{title.lower().replace(' ', '')}",
        application_url=f"https://boards.greenhouse.io/acme/jobs/{title.lower().replace(' ', '')}",
        destination_type=destination_type,
        destination_source=destination_source,
        destination_connector=destination_connector,
    )


@override_settings(GEMINI_API_KEY="", GROQ_API_KEY="")
class Phase9ResumeRecommendationTests(APITestCase):
    def setUp(self):
        cache.clear()
        self.user = User.objects.create_user(email="rec@example.com", password="StrongPassword!1", is_email_verified=True)
        self.other = User.objects.create_user(email="rec.other@example.com", password="StrongPassword!1", is_email_verified=True)
        self.profile = _create_verified_profile(self.user)

    def test_recommendation_weights_sum_to_100(self):
        self.assertEqual(sum(w for w, _ in RECOMMENDATION_FACTOR_WEIGHTS.values()), 100)

    def test_job_specific_recommendation_and_excluded_resumes(self):
        backend_res = _create_resume(
            self.user,
            title="Python Django Backend Resume",
            raw_text=(
                "Senior Python Django REST API engineer building PostgreSQL microservices and distributed systems "
                "for SaaS billing platforms. Built HireFlow Automation Engine."
            ),
            skills=["Python", "Django", "PostgreSQL", "Docker"],
            experience=[{"role_title": "Senior Backend Developer", "company": "FinScale", "description": "Python Django PostgreSQL APIs"}],
            projects=[{"title": "HireFlow Automation Engine", "tech_stack": ["Python", "Django", "PostgreSQL"]}],
            is_preferred=False,
        )
        frontend_res = _create_resume(
            self.user,
            title="React TypeScript Frontend Resume",
            raw_text=(
                "Frontend Engineer crafting React TypeScript Next.js UI design systems, accessibility workflows, "
                "and responsive component libraries for customer portals."
            ),
            skills=["React", "TypeScript", "Next.js", "CSS"],
            experience=[{"role_title": "Frontend Developer", "company": "PixelStudio", "description": "Built React TypeScript SPAs"}],
            projects=[{"title": "UI Design Kit", "tech_stack": ["React", "TypeScript"]}],
            is_preferred=True,  # Preferred by default, yet backend role should still pick backend_res!
            is_user_reviewed=False,  # Also tests unreviewed warning surfacing.
        )
        failed_res = _create_resume(
            self.user,
            title="Broken Failed Upload",
            raw_text="",
            skills=[],
            processing_status=Resume.STATUS_FAILED,
        )

        backend_job = _create_job(self.user, title="Senior Python Backend Engineer", required_skills=["Python", "Django", "PostgreSQL"])
        frontend_job = _create_job(self.user, title="Senior React Frontend Engineer", required_skills=["React", "TypeScript", "Next.js"])

        rec_backend = run_resume_recommendation(
            request_resume_recommendation(user=self.user, job=backend_job)[0]
        )
        self.assertEqual(rec_backend.outcome, ResumeRecommendation.OUTCOME_RECOMMENDED)
        self.assertEqual(rec_backend.recommended_resume_id, backend_res.id)
        alt_ids = {a["resume_id"]: a for a in rec_backend.alternatives}
        self.assertFalse(alt_ids[str(failed_res.id)]["eligible_for_recommendation"])
        self.assertTrue(alt_ids[str(frontend_res.id)]["has_unverified_warnings"])

        rec_frontend = run_resume_recommendation(
            request_resume_recommendation(user=self.user, job=frontend_job)[0]
        )
        self.assertEqual(rec_frontend.outcome, ResumeRecommendation.OUTCOME_RECOMMENDED)
        self.assertEqual(rec_frontend.recommended_resume_id, frontend_res.id)
        self.assertTrue(rec_frontend.has_unverified_warnings)
        self.assertIn("not been reviewed/confirmed", " ".join(rec_frontend.unverified_warnings))

    def test_no_suitable_resume_when_none_available_or_low_fit(self):
        job = _create_job(self.user, title="Senior Rust Blockchain Engineer", required_skills=["Rust", "Solana", "Cryptography"])
        rec_empty = run_resume_recommendation(request_resume_recommendation(user=self.user, job=job)[0])
        self.assertEqual(rec_empty.outcome, ResumeRecommendation.OUTCOME_NO_SUITABLE)
        self.assertIsNone(rec_empty.recommended_resume)

    def test_location_excluded_from_recommendation_and_staleness(self):
        _create_resume(
            self.user,
            title="Backend Resume",
            raw_text="Python Django PostgreSQL Senior Backend Developer API architecture.",
            skills=["Python", "Django", "PostgreSQL"],
        )
        job = _create_job(self.user, title="Python Backend Engineer", location="Mumbai")
        rec1 = run_resume_recommendation(request_resume_recommendation(user=self.user, job=job)[0])
        initial_score = float(rec1.fit_score)

        # Changing candidate city and job location must not affect score or trigger staleness.
        self.profile.city = "London"
        self.profile.save(update_fields=["city"])
        job.location = "San Francisco"
        job.save(update_fields=["location"])

        self.client.force_authenticate(user=self.user)
        res = self.client.get(reverse("job-resume-recommendation", args=[job.id]))
        self.assertEqual(res.status_code, status.HTTP_200_OK)
        self.assertFalse(res.json()["is_stale"])
        self.assertEqual(float(res.json()["fit_score"]), initial_score)

    def test_recommendation_edge_cases_mandatory_nontechnical_unreviewed_and_gibberish(self):
        # 1. Explicit mandatory skill (only 1-2 skills!) with zero overlap across profile+resumes -> no_suitable_resume
        rust_job = _create_job(
            self.user,
            title="Systems Engineer",
            required_skills=["Rust", "WebAssembly"],
            description="Systems role requiring mandatory Rust and WebAssembly programming.",
        )
        rust_job.analysis.structured_data["technical_requirements"] = {
            "programming_languages": [{"name": "Rust", "classification": "mandatory", "evidence": "Rust"}],
            "frameworks": [],
            "databases": [],
            "tools": [],
            "required_skills": [{"name": "WebAssembly", "evidence": "WebAssembly"}],
            "preferred_skills": [],
        }
        rust_job.analysis.save(update_fields=["structured_data"])
        _create_resume(
            self.user,
            title="Python Django Resume",
            raw_text="Python Django REST APIs PostgreSQL FinScale Corp B.Tech Computer Science",
            skills=["Python", "Django", "PostgreSQL"],
        )
        rec_rust = run_resume_recommendation(request_resume_recommendation(user=self.user, job=rust_job)[0])
        self.assertEqual(rec_rust.outcome, ResumeRecommendation.OUTCOME_NO_SUITABLE)
        self.assertIsNone(rec_rust.recommended_resume)

        # 2. Job with NO mandatory skills does not automatically reject -> recommends relevant resume!
        open_job = _create_job(
            self.user,
            title="Backend Software Developer",
            required_skills=[],
            description="General backend software developer role building APIs and cloud databases.",
        )
        open_job.analysis.structured_data["technical_requirements"] = {
            "programming_languages": [],
            "frameworks": [],
            "databases": [],
            "tools": [],
            "required_skills": [],
            "preferred_skills": [],
        }
        open_job.analysis.save(update_fields=["structured_data"])
        open_job.required_skills = []
        open_job.save(update_fields=["required_skills"])
        rec_open = run_resume_recommendation(request_resume_recommendation(user=self.user, job=open_job)[0])
        self.assertEqual(rec_open.outcome, ResumeRecommendation.OUTCOME_RECOMMENDED)

        # 3. Non-technical role matches non-technical resume over engineering resume!
        hr_user = User.objects.create_user(email="nontech@example.com", password="StrongPassword!1", is_email_verified=True)
        hr_prof = CandidateProfile.objects.create(
            user=hr_user,
            full_name="Maya HR",
            headline="People Operations Specialist",
            summary="Human resources, talent acquisition, onboarding, and employee engagement.",
        )
        Skill.objects.create(profile=hr_prof, name="Talent Acquisition", category=Skill.CATEGORY_NON_TECHNICAL)
        Skill.objects.create(profile=hr_prof, name="Employee Onboarding", category=Skill.CATEGORY_NON_TECHNICAL)
        Education.objects.create(profile=hr_prof, institution="State University", degree="MBA", field_of_study="Human Resources")
        hr_resume = _create_resume(
            hr_user,
            title="HR Operations Specialist CV",
            raw_text="Managed talent acquisition, recruiting pipelines, candidate onboarding, stakeholder alignment, and HR policy compliance.",
            skills=["Talent Acquisition", "Employee Onboarding", "Recruiting"],
            experience=[{"role_title": "People Operations Lead", "company": "StaffCo", "description": "Led onboarding and recruiting."}],
            education=[{"degree": "MBA", "field_of_study": "Human Resources", "institution": "State University"}],
        )
        eng_alt = _create_resume(
            hr_user,
            title="C++ Firmware Resume",
            raw_text="Embedded C firmware microcontroller SPI I2C UART hardware drivers.",
            skills=["Embedded C", "SPI", "I2C"],
            is_preferred=True,
        )
        hr_job = _create_job(
            hr_user,
            title="HR Operations Coordinator",
            required_skills=[],
            min_exp=1.0,
            description="Coordinate recruiting pipelines, candidate onboarding, and employee engagement policies.",
        )
        hr_job.required_skills = []
        hr_job.save(update_fields=["required_skills"])
        hr_job.analysis.structured_data["technical_requirements"] = {
            "programming_languages": [],
            "frameworks": [],
            "databases": [],
            "tools": [],
            "required_skills": [],
            "preferred_skills": [],
        }
        hr_job.analysis.structured_data["other_requirements"]["responsibilities"] = [
            {"text": "Coordinate recruiting pipelines and employee onboarding workflows", "classification": "mandatory", "evidence": "onboarding"}
        ]
        hr_job.analysis.save(update_fields=["structured_data"])
        rec_hr = run_resume_recommendation(request_resume_recommendation(user=hr_user, job=hr_job)[0])
        self.assertEqual(rec_hr.outcome, ResumeRecommendation.OUTCOME_RECOMMENDED)
        self.assertEqual(rec_hr.recommended_resume_id, hr_resume.id)
        self.assertNotEqual(rec_hr.recommended_resume_id, eng_alt.id)

        # 4. Sole resume with gibberish/zero relevant evidence is NOT recommended just because it's the only resume!
        gib_user = User.objects.create_user(email="gibberish@example.com", password="StrongPassword!1", is_email_verified=True)
        _create_resume(
            gib_user,
            title="Random Unrelated Upload",
            raw_text="Lorem ipsum dolor sit amet xyz123 unrelated hobbies baking gardening",
            skills=["Gardening"],
            is_user_reviewed=False,
        )
        gib_job = _create_job(gib_user, title="Staff Backend Engineer", required_skills=[], description="Architect distributed services and APIs.")
        gib_job.required_skills = []
        gib_job.save(update_fields=["required_skills"])
        gib_job.analysis.structured_data["technical_requirements"] = {
            "programming_languages": [],
            "frameworks": [],
            "databases": [],
            "tools": [],
            "required_skills": [],
            "preferred_skills": [],
        }
        gib_job.analysis.save(update_fields=["structured_data"])
        rec_gib = run_resume_recommendation(request_resume_recommendation(user=gib_user, job=gib_job)[0])
        self.assertEqual(rec_gib.outcome, ResumeRecommendation.OUTCOME_NO_SUITABLE)
        self.assertIsNone(rec_gib.recommended_resume)

        # 5. Unreviewed resume information is never silently copied into verified fields or tailored content.
        unrev_user = User.objects.create_user(email="unrev@example.com", password="StrongPassword!1", is_email_verified=True)
        unrev_prof = CandidateProfile.objects.create(user=unrev_user, full_name="Verified NameOnly", is_verified=True)
        Skill.objects.create(profile=unrev_prof, name="Python", category=Skill.CATEGORY_TECHNICAL, is_verified=True)
        unrev_res = _create_resume(
            unrev_user,
            title="Unreviewed Draft CV",
            raw_text="Python Django Senior Engineer with SecretUnverifiedCert and phone +1000000000",
            skills=["Python", "UnreviewedGoSkill"],
            reviewed_personal={"full_name": "Verified NameOnly", "phone": "+1000000000"},
            is_user_reviewed=False,
        )
        unrev_job = _create_job(unrev_user, title="Python Developer", required_skills=["Python"])
        rec_unrev = run_resume_recommendation(request_resume_recommendation(user=unrev_user, job=unrev_job)[0])
        self.assertTrue(rec_unrev.has_unverified_warnings)
        prep_unrev, _ = request_application_preparation(user=unrev_user, job=unrev_job)
        prep_unrev = run_application_preparation(prep_unrev, use_ai_answers=False)
        phone_map = prep_unrev.field_mappings.get(field_key="phone")
        self.assertEqual(phone_map.display_value, "")
        self.assertEqual(phone_map.verification_status, "missing")
        # Tailored resume proposal also ignores unreviewed skills!
        tailored_unrev = TailoredResume.objects.create(
            user=unrev_user, canonical_job=unrev_job, source_resume=unrev_res, version_number=1
        )
        tailored_unrev = run_resume_tailoring(tailored_unrev, use_ai=False)
        self.assertNotIn("UnreviewedGoSkill", tailored_unrev.proposed_sections.get("skills_ordered", []))


@override_settings(GEMINI_API_KEY="", GROQ_API_KEY="")
class Phase9TailoringAndPreparationTests(APITestCase):
    def setUp(self):
        cache.clear()
        self.user = User.objects.create_user(email="prep@example.com", password="StrongPassword!1", is_email_verified=True)
        self.other = User.objects.create_user(email="prep.other@example.com", password="StrongPassword!1", is_email_verified=True)
        self.profile = _create_verified_profile(self.user)
        self.resume = _create_resume(
            self.user,
            title="Core Backend CV",
            raw_text="Python Django PostgreSQL Senior Backend Developer at FinScale Corp. B.Tech NIT.",
            skills=["Python", "Django", "PostgreSQL", "Docker"],
            experience=[{"role_title": "Senior Backend Developer", "company": "FinScale Corp", "description": "Built Django APIs."}],
            projects=[{"title": "HireFlow Automation Engine", "tech_stack": ["Python", "Django"]}],
            is_preferred=True,
        )
        self.job = _create_job(self.user, title="Senior Python Backend Engineer", required_skills=["Python", "Django", "PostgreSQL"])

    def test_tailoring_mocked_ai_scrubs_fabricated_skills_requires_approval_and_download_guard(self):
        with tempfile.TemporaryDirectory() as tmp_storage:
            with override_settings(PRIVATE_STORAGE_ROOT=tmp_storage):
                tailored = TailoredResume.objects.create(
                    user=self.user,
                    canonical_job=self.job,
                    source_resume=self.resume,
                    version_number=1,
                    status=TailoredResume.STATUS_PENDING,
                )
                mocked_json = json.dumps(
                    {
                        "proposed_title": "Core Backend CV — Tailored for Senior Python Backend Engineer",
                        "proposed_sections": {
                            "summary": "Backend engineer focused on Python and Django systems.",
                            "skills_ordered": ["Django", "Python", "InventedRustFramework"],
                            "experience_highlights": [
                                {
                                    "title": "Senior Backend Developer",
                                    "organization": "FinScale Corp",
                                    "period": "2021 - Present",
                                    "bullets": ["Built scalable Python Django APIs."],
                                },
                                {
                                    "title": "Fake CTO",
                                    "organization": "ImaginaryUnicornInc",
                                    "period": "2019 - 2020",
                                    "bullets": ["Invented company metrics."],
                                },
                            ],
                            "project_highlights": [],
                            "education_summary": ["B.Tech Computer Science - NIT"],
                            "certifications": ["AWS Solutions Architect Associate", "Invented Nobel Cert"],
                        },
                        "changes_summary": ["Highlighted Django and Python at top of skills list."],
                        "clarifications_needed": [],
                    }
                )
                with patch(
                    "apps.ai.service.GeminiProvider.is_configured",
                    return_value=True,
                ), patch(
                    "apps.ai.service.GeminiProvider.generate",
                    return_value=AIProviderResult(
                        raw_text=mocked_json,
                        provider="gemini",
                        model_id="gemini-3.5-flash-lite",
                        input_tokens=150,
                        output_tokens=180,
                        total_tokens=330,
                    ),
                ):
                    result = run_resume_tailoring(tailored, use_ai=True)

                self.assertEqual(result.status, TailoredResume.STATUS_PROPOSED)
                self.assertFalse(result.is_approved)
                self.assertTrue(result.ai_used)
                # Fabricated items MUST be stripped and flagged transparently!
                self.assertEqual(result.proposed_sections["skills_ordered"], ["Django", "Python"])
                self.assertEqual(len(result.proposed_sections["experience_highlights"]), 1)
                self.assertEqual(result.proposed_sections["certifications"], ["AWS Solutions Architect Associate"])
                self.assertGreaterEqual(len(result.evidence_warnings), 3)

                # Original Resume row remains completely untouched!
                self.resume.refresh_from_db()
                self.assertEqual(self.resume.title, "Core Backend CV")

                self.client.force_authenticate(user=self.user)
                download_url = reverse("tailored-resume-download", args=[result.id])
                self.assertEqual(self.client.get(download_url).status_code, status.HTTP_409_CONFLICT)

                approve_res = self.client.post(reverse("tailored-resume-approve", args=[result.id]))
                self.assertEqual(approve_res.status_code, status.HTTP_200_OK)
                self.assertTrue(approve_res.json()["is_approved"])
                self.assertTrue(approve_res.json()["approval_valid"])

                dl_ok = self.client.get(download_url)
                self.assertEqual(dl_ok.status_code, status.HTTP_200_OK)
                self.assertEqual(dl_ok["X-Content-Type-Options"], "nosniff")
                self.assertEqual(dl_ok["Cache-Control"], "private, no-store")
                self.assertIn(".docx", dl_ok["Content-Disposition"])
                docx_obj = Document(io.BytesIO(dl_ok.content))
                docx_text = "\n".join(p.text for p in docx_obj.paragraphs)
                self.assertIn("Aayush Engineer", docx_text)
                self.assertIn("Senior Backend Developer", docx_text)
                self.assertIn("2021 - Present", docx_text)
                self.assertIn("AWS Solutions Architect Associate", docx_text)

                dl_pdf = self.client.get(f"{download_url}?export=pdf")
                self.assertEqual(dl_pdf.status_code, status.HTTP_200_OK)
                self.assertEqual(dl_pdf["Content-Type"], "application/pdf")
                self.assertIn(".pdf", dl_pdf["Content-Disposition"])
                pdf_doc = pymupdf.open(stream=dl_pdf.content, filetype="pdf")
                pdf_text = "\n".join(page.get_text() for page in pdf_doc)
                self.assertIn("Aayush Engineer", pdf_text)
                self.assertIn("Senior Backend Developer", pdf_text)
                self.assertIn("2021 - Present", pdf_text)

                dl_txt = self.client.get(f"{download_url}?export=txt")
                self.assertEqual(dl_txt.status_code, status.HTTP_200_OK)
                self.assertIn("text/plain", dl_txt["Content-Type"])
                self.assertEqual(self.client.get(f"{download_url}?export=exe").status_code, status.HTTP_400_BAD_REQUEST)

                # Editing tailored sections MUST clear previous approval!
                new_sections = {**approve_res.json()["proposed_sections"], "summary": "Updated summary line."}
                patch_res = self.client.patch(
                    reverse("tailored-resume-detail", args=[result.id]),
                    {"proposed_sections": new_sections},
                    format="json",
                )
                self.assertEqual(patch_res.status_code, status.HTTP_200_OK)
                self.assertFalse(patch_res.json()["is_approved"])
                self.assertFalse(patch_res.json()["approval_valid"])
                self.assertEqual(self.client.get(download_url).status_code, status.HTTP_409_CONFLICT)

                # Rejecting clears approval cleanly without affecting original Resume.
                reject_res = self.client.post(reverse("tailored-resume-reject", args=[result.id]), {"reason": "Use original"})
                self.assertEqual(reject_res.status_code, status.HTTP_200_OK)
                self.assertEqual(reject_res.json()["status"], TailoredResume.STATUS_REJECTED)

    def test_tailoring_permanent_ai_error_surfaces_instead_of_masking(self):
        tailored = TailoredResume.objects.create(
            user=self.user,
            canonical_job=self.job,
            source_resume=self.resume,
            version_number=1,
            status=TailoredResume.STATUS_PENDING,
        )
        with patch(
            "apps.ai.service.AIService.execute",
            side_effect=AIPermanentError("Malformed prompt config", category="bad_request"),
        ):
            with self.assertRaises(AIPermanentError):
                run_resume_tailoring(tailored, use_ai=True)

    def test_full_preparation_readiness_rules_conflicts_sensitive_and_portal_checks(self):
        # Connect Naukri initially (unknown portal resume state -> blocks/holds readiness until confirmed)
        naukri = PortalConnection.objects.create(
            user=self.user,
            portal="naukri",
            status=PortalConnection.STATUS_CONNECTED,
        )
        naukri_job = _create_job(
            self.user,
            title="Senior Python Engineer (Naukri)",
            primary_source="naukri",
            destination_type=CanonicalJob.DEST_SAME_PORTAL,
            destination_source="naukri",
            destination_connector="naukri",
            location="Pune",
            description=(
                "We are hiring a Senior Python Engineer. Mandatory required skills: Python, Django, PostgreSQL. "
                "Requires B.Tech in Computer Science and 2+ years experience. Visa sponsorship available if needed."
            ),
        )
        # Create phone conflict on resume extraction -> MUST flag conflict without altering verified profile!
        ext = self.resume.extraction
        ext.reviewed_data["personal"]["phone"] = "+910000009999"
        ext.save(update_fields=["reviewed_data"])

        prep, _ = request_application_preparation(user=self.user, job=naukri_job)
        prep = run_application_preparation(prep, use_ai_answers=False)

        # Must be needs_user_input (because conflict + requested visa_sponsorship declaration exist!)
        self.assertEqual(prep.status, ApplicationPreparation.STATUS_NEEDS_USER_INPUT)
        self.assertTrue(any("Conflict" in c for c in prep.conflicts))
        self.profile.refresh_from_db()
        self.assertEqual(self.profile.phone, "+919999990001")  # Verified profile NEVER overwritten!

        # Verify sensitive placeholders exist: only visa_sponsorship is required by the job; others are optional!
        sens_map = {m.field_key: m for m in prep.field_mappings.filter(is_sensitive=True)}
        self.assertEqual(len(sens_map), 4)
        self.assertTrue(sens_map["visa_sponsorship"].is_required)
        self.assertFalse(sens_map["background_check_consent"].is_required)
        self.assertTrue(all(not f.display_value and not f.is_approved for f in sens_map.values()))

        # Resolve conflict + approve ONLY job-requested visa_sponsorship + approve answers (leaving optional sensitive fields empty!).
        self.client.force_authenticate(user=self.user)
        prep_url = reverse("application-preparation-detail", args=[prep.id])
        patch_payload = {
            "field_updates": [
                {"field_key": "phone", "display_value": "+919999990001", "is_approved": True},
                {"field_key": "visa_sponsorship", "display_value": "No sponsorship required", "is_approved": True},
            ],
            "answer_updates": [
                {"id": str(ans.id), "edited_answer": ans.effective_answer or "Confirmed", "is_approved": True}
                for ans in prep.answers.all()
            ],
        }
        p1 = self.client.patch(prep_url, patch_payload, format="json")
        self.assertEqual(p1.status_code, status.HTTP_200_OK)
        self.assertEqual(p1.json()["status"], ApplicationPreparation.STATUS_NEEDS_APPROVAL)  # Only portal confirmation remains!

        # Confirm mismatched resume on Naukri -> status becomes BLOCKED!
        alt_res = _create_resume(
            self.user,
            title="Old Junior CV",
            raw_text="PHP junior web templates",
            skills=["PHP"],
        )
        confirm_portal_resume_state(naukri, status="known", matched_library_resume=alt_res)
        self.client.post(reverse("application-preparation-refresh", args=[prep.id]), {}, format="json")
        prep = run_application_preparation(ApplicationPreparation.objects.get(pk=prep.id))
        self.assertEqual(prep.status, ApplicationPreparation.STATUS_BLOCKED)

        # Confirm matching resume on Naukri -> becomes READY!
        confirm_portal_resume_state(naukri, status="known", matched_library_resume=self.resume)
        prep = compute_preparation_readiness(ApplicationPreparation.objects.get(pk=prep.id))
        self.assertEqual(prep.status, ApplicationPreparation.STATUS_READY)

        # Editing an approved answer immediately clears approval and drops status from ready -> needs_approval!
        first_ans = prep.answers.first()
        p2 = self.client.patch(
            prep_url,
            {"answer_updates": [{"id": str(first_ans.id), "edited_answer": "Edited response text"}]},
            format="json",
        )
        self.assertEqual(p2.status_code, status.HTTP_200_OK)
        self.assertEqual(p2.json()["status"], ApplicationPreparation.STATUS_NEEDS_APPROVAL)
        first_ans.refresh_from_db()
        self.assertFalse(first_ans.is_approved)

    def test_sensitive_declaration_readiness_for_background_check_legal_and_optional_cases(self):
        self.client.force_authenticate(user=self.user)
        # 1. Job without any sensitive declaration requests: reaches READY without filling optional sensitive placeholders!
        clean_job = _create_job(
            self.user,
            title="Python Microservices Engineer",
            description="Hiring Python Django PostgreSQL engineer for API platform development.",
        )
        p_clean = run_application_preparation(request_application_preparation(user=self.user, job=clean_job)[0], use_ai_answers=False)
        for m in p_clean.field_mappings.filter(is_sensitive=True):
            self.assertFalse(m.is_required)
        res_clean = self.client.patch(
            reverse("application-preparation-detail", args=[p_clean.id]),
            {
                "answer_updates": [
                    {"id": str(a.id), "edited_answer": a.effective_answer, "is_approved": True}
                    for a in p_clean.answers.all()
                ]
            },
            format="json",
        )
        self.assertEqual(res_clean.status_code, status.HTTP_200_OK)
        self.assertEqual(res_clean.json()["status"], ApplicationPreparation.STATUS_READY)

        # 2. Job requesting background-check consent + legal attestation blocks readiness until entered and approved.
        bg_job = _create_job(
            self.user,
            title="FinTech Python Engineer",
            description=(
                "Building Python Django APIs. Mandatory background check required before onboarding, "
                "and applicants must sign an application legal attestation."
            ),
        )
        p_bg = run_application_preparation(request_application_preparation(user=self.user, job=bg_job)[0], use_ai_answers=False)
        sens_bg = {m.field_key: m for m in p_bg.field_mappings.filter(is_sensitive=True)}
        self.assertTrue(sens_bg["background_check_consent"].is_required)
        self.assertTrue(sens_bg["legal_attestation"].is_required)
        self.assertFalse(sens_bg["visa_sponsorship"].is_required)
        self.assertFalse(sens_bg["work_authorization"].is_required)
        self.assertEqual(p_bg.status, ApplicationPreparation.STATUS_NEEDS_USER_INPUT)

        # Approving answers alone still leaves readiness waiting on background_check_consent and legal_attestation!
        r_partial = self.client.patch(
            reverse("application-preparation-detail", args=[p_bg.id]),
            {
                "answer_updates": [
                    {"id": str(a.id), "edited_answer": a.effective_answer or "Confirmed", "is_approved": True}
                    for a in p_bg.answers.all()
                ]
            },
            format="json",
        )
        self.assertEqual(r_partial.json()["status"], ApplicationPreparation.STATUS_NEEDS_USER_INPUT)

        r_done = self.client.patch(
            reverse("application-preparation-detail", args=[p_bg.id]),
            {
                "field_updates": [
                    {"field_key": "background_check_consent", "display_value": "Consent granted", "is_approved": True},
                    {"field_key": "legal_attestation", "display_value": "Attested accurate", "is_approved": True},
                ]
            },
            format="json",
        )
        self.assertEqual(r_done.json()["status"], ApplicationPreparation.STATUS_READY)

    def test_ineligible_and_sensitive_questions_never_auto_ready_or_guessed(self):
        # Create job requiring 10+ years experience -> ineligible
        senior_job = _create_job(
            self.user,
            title="Principal Architect",
            min_exp=10.0,
            description=(
                "Requires 10+ years of experience, Python, and mandatory US citizenship or work authorization check."
            ),
        )
        prep, _ = request_application_preparation(user=self.user, job=senior_job)
        prep = run_application_preparation(prep, use_ai_answers=False)

        self.assertEqual(prep.evaluation.eligibility_status, JobEvaluation.ELIGIBILITY_INELIGIBLE)
        self.assertEqual(prep.status, ApplicationPreparation.STATUS_BLOCKED)
        # Sensitive legal answer created with empty draft_answer and requires_approval!
        sens_ans = prep.answers.filter(is_sensitive=True).first()
        self.assertIsNotNone(sens_ans)
        self.assertEqual(sens_ans.draft_answer, "")
        self.assertTrue(sens_ans.requires_user_approval)

    def test_incomplete_profile_produces_needs_clarification_instead_of_hallucination(self):
        sparse_user = User.objects.create_user(email="sparse@example.com", password="StrongPassword!1", is_email_verified=True)
        sparse_job = _create_job(sparse_user, title="Backend Developer")
        prep, _ = request_application_preparation(user=sparse_user, job=sparse_job)
        prep = run_application_preparation(prep, use_ai_answers=False)

        proj_ans = prep.answers.get(question_key="relevant_project")
        self.assertEqual(proj_ans.status, ApplicationAnswer.STATUS_NEEDS_CLARIFICATION)
        self.assertEqual(proj_ans.draft_answer, "")
        self.assertIn("Candidate Profile is incomplete", proj_ans.clarification_prompt)

        # Profile present with skill only and zero projects -> project prompt explicitly notes missing verified projects.
        prof = CandidateProfile.objects.create(user=sparse_user, full_name="Sparse Dev", is_verified=True)
        Skill.objects.create(profile=prof, name="Python", category=Skill.CATEGORY_TECHNICAL, is_verified=True)
        prep2 = run_application_preparation(prep, use_ai_answers=False)
        proj_ans2 = prep2.answers.get(question_key="relevant_project")
        self.assertEqual(proj_ans2.status, ApplicationAnswer.STATUS_NEEDS_CLARIFICATION)
        self.assertEqual(proj_ans2.draft_answer, "")
        self.assertIn("No verified projects", proj_ans2.clarification_prompt)

    def test_cross_user_isolation_and_no_submission_routes(self):
        prep, _ = request_application_preparation(user=self.user, job=self.job)
        prep = run_application_preparation(prep)
        tailored = run_resume_tailoring(
            TailoredResume.objects.create(
                user=self.user, canonical_job=self.job, source_resume=self.resume, version_number=1
            ),
            use_ai=False,
        )
        ans = prep.answers.first()

        self.client.force_authenticate(user=self.other)
        protected_gets = [
            reverse("job-resume-recommendation", args=[self.job.id]),
            reverse("job-tailored-resume", args=[self.job.id]),
            reverse("tailored-resume-detail", args=[tailored.id]),
            reverse("tailored-resume-download", args=[tailored.id]),
            reverse("job-application-preparation", args=[self.job.id]),
            reverse("application-preparation-detail", args=[prep.id]),
        ]
        for url in protected_gets:
            self.assertEqual(self.client.get(url).status_code, status.HTTP_404_NOT_FOUND)

        self.assertEqual(
            self.client.post(reverse("tailored-resume-approve", args=[tailored.id])).status_code,
            status.HTTP_404_NOT_FOUND,
        )
        self.assertEqual(
            self.client.post(reverse("application-answer-regenerate", args=[prep.id, ans.id])).status_code,
            status.HTTP_404_NOT_FOUND,
        )

        # Ensure Phase 10 submission / application history routes are completely absent.
        def _collect_paths(patterns):
            found = []
            for p in patterns:
                if isinstance(p, URLPattern):
                    found.append(str(p.pattern))
                elif isinstance(p, URLResolver):
                    found.extend(_collect_paths(p.url_patterns))
            return found

        all_routes = " ".join(_collect_paths(get_resolver().url_patterns)).lower()
        for forbidden_seg in ("submit", "application-history", "auto-apply"):
            self.assertNotIn(forbidden_seg, all_routes)

    def test_ai_answer_drafting_evidence_validation_and_regeneration_clears_approval(self):
        prep, _ = request_application_preparation(user=self.user, job=self.job)
        prep = run_application_preparation(prep, use_ai_answers=False)
        ans = prep.answers.get(question_key="why_role_company")
        ans.is_approved = True
        ans.approved_text_hash = "oldhash"
        ans.status = ApplicationAnswer.STATUS_APPROVED
        ans.save(update_fields=["is_approved", "approved_text_hash", "status"])

        mock_answer_json = json.dumps(
            {
                "draft_answer": "My verified Python and Django experience aligns directly with Senior Python Backend Engineer.",
                "supporting_evidence": [
                    {"source_field": "Skill", "excerpt": "Python"},
                    {"source_field": "Invented", "excerpt": "Nonexistent Nobel Award 2025"},
                ],
                "needs_clarification": False,
                "clarification_prompt": "",
            }
        )
        with patch(
            "apps.ai.service.GeminiProvider.is_configured",
            return_value=True,
        ), patch(
            "apps.ai.service.GeminiProvider.generate",
            return_value=AIProviderResult(
                raw_text=mock_answer_json,
                provider="gemini",
                model_id="gemini-3.5-flash-lite",
                input_tokens=90,
                output_tokens=60,
                total_tokens=150,
            ),
        ):
            result = regenerate_answer_task(str(ans.id), use_ai=True)
        self.assertEqual(result, "completed")
        ans.refresh_from_db()
        self.assertTrue(ans.ai_used)
        self.assertFalse(ans.is_approved)
        self.assertEqual(ans.approved_text_hash, "")
        self.assertEqual(len(ans.supporting_evidence), 1)
        self.assertEqual(ans.supporting_evidence[0]["excerpt"], "Python")
        self.assertTrue(ans.evidence_warnings)


@override_settings(GEMINI_API_KEY="", GROQ_API_KEY="")
class Phase9CeleryAndSignalTests(APITestCase):
    def setUp(self):
        cache.clear()
        self.user = User.objects.create_user(email="celery.p9@example.com", password="StrongPassword!1", is_email_verified=True)
        self.profile = _create_verified_profile(self.user)
        self.resume = _create_resume(
            self.user,
            title="Primary Backend Resume",
            raw_text="Python Django PostgreSQL Senior Backend Developer FinScale",
            skills=["Python", "Django", "PostgreSQL"],
        )
        self.job = _create_job(self.user, title="Backend Developer")

    def test_celery_tasks_handle_timeouts_and_signal_staleness(self):
        rec, _ = request_resume_recommendation(user=self.user, job=self.job)
        with patch("apps.jobs.tasks.run_resume_recommendation", side_effect=SoftTimeLimitExceeded()):
            self.assertEqual(recommend_resume_task(str(rec.id)), "failed")
        rec.refresh_from_db()
        self.assertEqual(rec.status, ResumeRecommendation.STATUS_FAILED)

        tailored = TailoredResume.objects.create(
            user=self.user, canonical_job=self.job, source_resume=self.resume, version_number=1
        )
        with patch("apps.jobs.tasks.run_resume_tailoring", side_effect=SoftTimeLimitExceeded()):
            self.assertEqual(tailor_resume_task(str(tailored.id)), "failed")
        tailored.refresh_from_db()
        self.assertEqual(tailored.status, TailoredResume.STATUS_FAILED)

        prep, _ = request_application_preparation(user=self.user, job=self.job)
        with patch("apps.jobs.tasks.run_application_preparation", side_effect=SoftTimeLimitExceeded()):
            self.assertEqual(prepare_application_task(str(prep.id)), "failed")
        prep.refresh_from_db()
        self.assertEqual(prep.status, ApplicationPreparation.STATUS_FAILED)

        # Complete preparation cleanly, then modify verified skill -> staleness triggers!
        prep = run_application_preparation(prep)
        self.assertIn(prep.status, {ApplicationPreparation.STATUS_NEEDS_USER_INPUT, ApplicationPreparation.STATUS_NEEDS_APPROVAL})
        Skill.objects.create(profile=self.profile, name="Kubernetes", category=Skill.CATEGORY_TECHNICAL)
        prep.refresh_from_db()
        self.assertEqual(prep.status, ApplicationPreparation.STATUS_STALE)

        # Answer regenerate failure leaves answer marked failed rather than crashed.
        ans = prep.answers.first()
        with patch("apps.jobs.tasks.regenerate_single_answer", side_effect=OperationalError("db busy")):
            outcome = regenerate_answer_task.apply(args=[str(ans.id)]).get()
        self.assertEqual(outcome, "failed")
        ans.refresh_from_db()
        self.assertEqual(ans.status, ApplicationAnswer.STATUS_FAILED)
