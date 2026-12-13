from django.contrib.auth import get_user_model
from django.urls import reverse
from rest_framework import status
from rest_framework.test import APITestCase

from .models import CandidateProfile, Education, Experience, Internship, Language, Project, Skill

User = get_user_model()


class CandidateProfileTests(APITestCase):
    def setUp(self):
        self.user_a = User.objects.create_user(
            email="candidate.a@example.com",
            password="StrongPassword!1",
            is_email_verified=True,
        )
        self.user_b = User.objects.create_user(
            email="candidate.b@example.com",
            password="StrongPassword!2",
            is_email_verified=True,
        )
        self.profile_url = reverse("candidate-profile")

    def test_unauthenticated_access_is_rejected(self):
        urls = [
            self.profile_url,
            reverse("candidate-education-list"),
            reverse("candidate-skill-list"),
            reverse("candidate-experience-list"),
            reverse("candidate-internship-list"),
            reverse("candidate-project-list"),
            reverse("candidate-certification-list"),
            reverse("candidate-language-list"),
        ]
        for url in urls:
            self.assertEqual(self.client.get(url).status_code, status.HTTP_403_FORBIDDEN)
            self.assertEqual(self.client.post(url, {}, format="json").status_code, status.HTTP_403_FORBIDDEN)

    def test_candidate_profile_create_retrieve_update_and_provenance(self):
        self.client.force_authenticate(user=self.user_a)

        self.assertEqual(self.client.get(self.profile_url).status_code, status.HTTP_404_NOT_FOUND)

        create_res = self.client.post(
            self.profile_url,
            {
                "full_name": "Aayush Bhakare",
                "headline": "Backend Developer",
                "phone": "+91 9876543210",
                "city": "Pune",
                "country": "India",
                "github_url": "https://github.com/aayushbhakare",
                "source": "resume_extracted",
                "is_verified": False,
            },
            format="json",
        )
        self.assertEqual(create_res.status_code, status.HTTP_201_CREATED)
        data = create_res.json()
        self.assertEqual(data["email"], "candidate.a@example.com")
        self.assertEqual(data["source"], CandidateProfile.SOURCE_USER)
        self.assertTrue(data["is_verified"])

        dup_res = self.client.post(self.profile_url, {"full_name": "Duplicate"}, format="json")
        self.assertEqual(dup_res.status_code, status.HTTP_400_BAD_REQUEST)

        patch_res = self.client.patch(
            self.profile_url,
            {"headline": "Python Backend Engineer", "source": "resume_extracted", "is_verified": False},
            format="json",
        )
        self.assertEqual(patch_res.status_code, status.HTTP_200_OK)
        self.assertEqual(patch_res.json()["headline"], "Python Backend Engineer")
        self.assertEqual(patch_res.json()["source"], CandidateProfile.SOURCE_USER)
        self.assertTrue(patch_res.json()["is_verified"])

        bad_phone = self.client.patch(self.profile_url, {"phone": "abc"}, format="json")
        self.assertEqual(bad_phone.status_code, status.HTTP_400_BAD_REQUEST)
        bad_name = self.client.patch(self.profile_url, {"full_name": "   "}, format="json")
        self.assertEqual(bad_name.status_code, status.HTTP_400_BAD_REQUEST)

    def test_section_creation_requires_existing_profile(self):
        self.client.force_authenticate(user=self.user_a)
        res = self.client.post(
            reverse("candidate-skill-list"),
            {"name": "Python", "category": "technical"},
            format="json",
        )
        self.assertEqual(res.status_code, status.HTTP_400_BAD_REQUEST)

    def test_all_related_sections_crud_and_validation(self):
        self.client.force_authenticate(user=self.user_a)
        self.client.post(self.profile_url, {"full_name": "Candidate A"}, format="json")

        # Education
        bad_edu = self.client.post(
            reverse("candidate-education-list"),
            {
                "institution": "ABC University",
                "degree": "B.Tech",
                "start_date": "2024-05-01",
                "end_date": "2020-05-01",
            },
            format="json",
        )
        self.assertEqual(bad_edu.status_code, status.HTTP_400_BAD_REQUEST)

        edu_res = self.client.post(
            reverse("candidate-education-list"),
            {
                "institution": "ABC University",
                "degree": "B.Tech",
                "field_of_study": "Computer Science",
                "start_date": "2021-08-01",
                "is_current": True,
                "grade": "8.8 CGPA",
            },
            format="json",
        )
        self.assertEqual(edu_res.status_code, status.HTTP_201_CREATED)
        edu_id = edu_res.json()["id"]
        # Partial PATCH adding end_date while is_current remains True fails cleanly.
        self.assertEqual(
            self.client.patch(
                reverse("candidate-education-detail", args=[edu_id]),
                {"end_date": "2025-05-01"},
                format="json",
            ).status_code,
            status.HTTP_400_BAD_REQUEST,
        )
        self.assertEqual(
            self.client.patch(
                reverse("candidate-education-detail", args=[edu_id]),
                {"is_current": False, "end_date": "2025-05-01"},
                format="json",
            ).status_code,
            status.HTTP_200_OK,
        )

        # Skills (technical + non-technical + duplicate guard)
        skill_res = self.client.post(
            reverse("candidate-skill-list"),
            {"name": "Python", "category": "technical", "proficiency": "advanced", "years_of_experience": "2.5"},
            format="json",
        )
        self.assertEqual(skill_res.status_code, status.HTTP_201_CREATED)
        self.assertEqual(
            self.client.post(
                reverse("candidate-skill-list"),
                {"name": "python", "category": "technical"},
                format="json",
            ).status_code,
            status.HTTP_400_BAD_REQUEST,
        )
        self.assertEqual(
            self.client.post(
                reverse("candidate-skill-list"),
                {"name": "Technical Writing", "category": "non_technical"},
                format="json",
            ).status_code,
            status.HTTP_201_CREATED,
        )

        # Experience
        exp_res = self.client.post(
            reverse("candidate-experience-list"),
            {
                "company_name": "Acme Corp",
                "role_title": "Software Engineer",
                "work_mode": "hybrid",
                "start_date": "2025-06-01",
                "is_current": True,
            },
            format="json",
        )
        self.assertEqual(exp_res.status_code, status.HTTP_201_CREATED)

        # Internship
        intern_res = self.client.post(
            reverse("candidate-internship-list"),
            {
                "company_name": "Beta Labs",
                "role_title": "Backend Intern",
                "start_date": "2024-06-01",
                "end_date": "2024-08-31",
            },
            format="json",
        )
        self.assertEqual(intern_res.status_code, status.HTTP_201_CREATED)

        # Project
        proj_res = self.client.post(
            reverse("candidate-project-list"),
            {
                "title": "HireFlow",
                "tech_stack": ["Python", "Django", "PostgreSQL"],
                "repo_url": "https://github.com/aayushbhakare/hireflow",
                "is_ongoing": True,
            },
            format="json",
        )
        self.assertEqual(proj_res.status_code, status.HTTP_201_CREATED)
        self.assertEqual(proj_res.json()["tech_stack"], ["Python", "Django", "PostgreSQL"])

        # Certification
        bad_cert = self.client.post(
            reverse("candidate-certification-list"),
            {
                "name": "AWS SAA",
                "issuing_organization": "AWS",
                "issue_date": "2025-01-01",
                "expiration_date": "2024-01-01",
            },
            format="json",
        )
        self.assertEqual(bad_cert.status_code, status.HTTP_400_BAD_REQUEST)
        cert_res = self.client.post(
            reverse("candidate-certification-list"),
            {
                "name": "AWS SAA",
                "issuing_organization": "AWS",
                "issue_date": "2025-01-01",
                "does_not_expire": True,
            },
            format="json",
        )
        self.assertEqual(cert_res.status_code, status.HTTP_201_CREATED)

        # Language
        lang_res = self.client.post(
            reverse("candidate-language-list"),
            {"name": "English", "proficiency": "fluent"},
            format="json",
        )
        self.assertEqual(lang_res.status_code, status.HTTP_201_CREATED)
        self.assertEqual(
            self.client.post(
                reverse("candidate-language-list"),
                {"name": "english", "proficiency": "native"},
                format="json",
            ).status_code,
            status.HTTP_400_BAD_REQUEST,
        )

        # Profile GET returns all related sections
        profile_get = self.client.get(self.profile_url).json()
        self.assertEqual(len(profile_get["educations"]), 1)
        self.assertEqual(len(profile_get["skills"]), 2)
        self.assertEqual(len(profile_get["experiences"]), 1)
        self.assertEqual(len(profile_get["internships"]), 1)
        self.assertEqual(len(profile_get["projects"]), 1)
        self.assertEqual(len(profile_get["certifications"]), 1)
        self.assertEqual(len(profile_get["languages"]), 1)

        # Delete works
        del_res = self.client.delete(reverse("candidate-skill-detail", args=[skill_res.json()["id"]]))
        self.assertEqual(del_res.status_code, status.HTTP_204_NO_CONTENT)
        self.assertEqual(Skill.objects.count(), 1)

    def test_cross_user_isolation(self):
        profile_a = CandidateProfile.objects.create(user=self.user_a, full_name="User A")
        edu_a = Education.objects.create(profile=profile_a, institution="Uni A", degree="BSc")
        skill_a = Skill.objects.create(profile=profile_a, name="Django", category="technical")
        exp_a = Experience.objects.create(profile=profile_a, company_name="Co A", role_title="Dev")
        intern_a = Internship.objects.create(profile=profile_a, company_name="Co B", role_title="Intern")
        proj_a = Project.objects.create(profile=profile_a, title="Proj A")
        cert_a = profile_a.certifications.create(name="Cert A", issuing_organization="Org A")
        lang_a = Language.objects.create(profile=profile_a, name="Hindi", proficiency="native")

        CandidateProfile.objects.create(user=self.user_b, full_name="User B")
        self.client.force_authenticate(user=self.user_b)

        # User B sees only their own empty lists and own profile.
        self.assertEqual(self.client.get(self.profile_url).json()["full_name"], "User B")
        self.assertEqual(self.client.get(reverse("candidate-education-list")).json(), [])

        detail_targets = [
            reverse("candidate-education-detail", args=[edu_a.pk]),
            reverse("candidate-skill-detail", args=[skill_a.pk]),
            reverse("candidate-experience-detail", args=[exp_a.pk]),
            reverse("candidate-internship-detail", args=[intern_a.pk]),
            reverse("candidate-project-detail", args=[proj_a.pk]),
            reverse("candidate-certification-detail", args=[cert_a.pk]),
            reverse("candidate-language-detail", args=[lang_a.pk]),
        ]
        for detail_url in detail_targets:
            self.assertEqual(self.client.get(detail_url).status_code, status.HTTP_404_NOT_FOUND)
            self.assertEqual(self.client.patch(detail_url, {}, format="json").status_code, status.HTTP_404_NOT_FOUND)
            self.assertEqual(self.client.delete(detail_url).status_code, status.HTTP_404_NOT_FOUND)

        self.assertEqual(Education.objects.count(), 1)
        self.assertEqual(Skill.objects.count(), 1)

    def test_integrity_error_on_save_returns_400(self):
        from django.db import IntegrityError
        from unittest.mock import patch

        self.client.force_authenticate(user=self.user_a)
        with patch("apps.candidates.views.CandidateProfileSerializer.save", side_effect=IntegrityError("dup")):
            res = self.client.post(self.profile_url, {"full_name": "Race User"}, format="json")
        self.assertEqual(res.status_code, status.HTTP_400_BAD_REQUEST)

        CandidateProfile.objects.create(user=self.user_a, full_name="Race User")
        with patch("apps.candidates.views.SkillSerializer.save", side_effect=IntegrityError("dup")):
            skill_res = self.client.post(
                reverse("candidate-skill-list"),
                {"name": "Python", "category": "technical"},
                format="json",
            )
        self.assertEqual(skill_res.status_code, status.HTTP_400_BAD_REQUEST)
