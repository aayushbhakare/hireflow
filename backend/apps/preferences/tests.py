from django.contrib.auth import get_user_model
from django.urls import reverse
from rest_framework import status
from rest_framework.test import APITestCase

from apps.candidates.models import CandidateProfile, Skill

from .models import JobPreference

User = get_user_model()


class JobPreferencesTests(APITestCase):
    def setUp(self):
        self.user_a = User.objects.create_user(
            email="pref.a@example.com",
            password="StrongPassword!1",
            is_email_verified=True,
        )
        self.user_b = User.objects.create_user(
            email="pref.b@example.com",
            password="StrongPassword!2",
            is_email_verified=True,
        )
        self.url = reverse("job-preferences")

    def test_unauthenticated_access_rejected(self):
        self.assertEqual(self.client.get(self.url).status_code, status.HTTP_403_FORBIDDEN)
        self.assertEqual(self.client.post(self.url, {}).status_code, status.HTTP_403_FORBIDDEN)
        self.assertEqual(self.client.patch(self.url, {}).status_code, status.HTTP_403_FORBIDDEN)
        self.assertEqual(self.client.delete(self.url).status_code, status.HTTP_403_FORBIDDEN)

    def test_crud_normalization_and_profile_independence(self):
        profile = CandidateProfile.objects.create(
            user=self.user_a,
            full_name="Candidate One",
            city="Mumbai",
        )
        Skill.objects.create(profile=profile, name="PostgreSQL", category=Skill.CATEGORY_TECHNICAL)

        self.client.force_authenticate(user=self.user_a)
        self.assertEqual(self.client.get(self.url).status_code, status.HTTP_404_NOT_FOUND)

        create_payload = {
            "target_roles": ["  Backend Engineer ", "backend engineer", "Python Developer"],
            "salary_min": 1200000,
            "salary_max": 2000000,
            "salary_currency": "INR",
            "experience_level": "junior",
            "min_experience_years": "1.0",
            "max_experience_years": "3.5",
            "employment_types": ["full_time", "contract", "full_time"],
            "work_modes": ["remote", "hybrid"],
            "preferred_locations": ["Bengaluru", "bengaluru", "Pune"],
            "preferred_industries": ["FinTech", "Developer Tools"],
            "preferred_skills": ["Python", "Django", "python"],
            "excluded_companies": ["Acme Outsourcing", "Beta Corp"],
            "notice_period_days": 30,
        }
        create_res = self.client.post(self.url, create_payload, format="json")
        self.assertEqual(create_res.status_code, status.HTTP_201_CREATED)
        data = create_res.json()
        self.assertEqual(data["target_roles"], ["Backend Engineer", "Python Developer"])
        self.assertEqual(data["preferred_locations"], ["Bengaluru", "Pune"])
        self.assertEqual(data["preferred_skills"], ["Python", "Django"])
        self.assertEqual(data["employment_types"], ["full_time", "contract"])
        self.assertEqual(data["excluded_companies"], ["Acme Outsourcing", "Beta Corp"])

        # Duplicate creation blocked
        dup_res = self.client.post(self.url, {"target_roles": ["SRE"]}, format="json")
        self.assertEqual(dup_res.status_code, status.HTTP_400_BAD_REQUEST)

        # Candidate profile stays completely untouched by preference locations/skills
        profile.refresh_from_db()
        self.assertEqual(profile.city, "Mumbai")
        self.assertEqual(list(profile.skills.values_list("name", flat=True)), ["PostgreSQL"])

        # Retrieve and partial update
        get_res = self.client.get(self.url)
        self.assertEqual(get_res.status_code, status.HTTP_200_OK)

        patch_res = self.client.patch(
            self.url,
            {"target_roles": ["Platform Engineer"], "is_active": False},
            format="json",
        )
        self.assertEqual(patch_res.status_code, status.HTTP_200_OK)
        self.assertEqual(patch_res.json()["target_roles"], ["Platform Engineer"])
        self.assertFalse(patch_res.json()["is_active"])
        self.assertEqual(patch_res.json()["salary_min"], 1200000)

        # User B does not see or affect User A's preferences and can create minimal preferences
        self.client.force_authenticate(user=self.user_b)
        self.assertEqual(self.client.get(self.url).status_code, status.HTTP_404_NOT_FOUND)
        min_res = self.client.post(self.url, {"target_roles": ["Data Analyst"]}, format="json")
        self.assertEqual(min_res.status_code, status.HTTP_201_CREATED)
        self.assertEqual(JobPreference.objects.count(), 2)

        # Delete User A preferences cleanly
        self.client.force_authenticate(user=self.user_a)
        del_res = self.client.delete(self.url)
        self.assertEqual(del_res.status_code, status.HTTP_204_NO_CONTENT)
        self.assertEqual(self.client.get(self.url).status_code, status.HTTP_404_NOT_FOUND)
        self.assertEqual(JobPreference.objects.filter(user=self.user_b).count(), 1)

    def test_validation_rejects_invalid_and_contradictory_inputs(self):
        self.client.force_authenticate(user=self.user_a)

        invalid_cases = [
            {},
            {"target_roles": ["Dev"], "salary_min": 500000, "salary_max": 300000},
            {"target_roles": ["Dev"], "min_experience_years": 5, "max_experience_years": 2},
            {"target_roles": ["Dev"], "experience_level": "fresher", "min_experience_years": 4},
            {"target_roles": ["Dev"], "work_modes": ["moon"]},
            {"target_roles": ["Dev"], "employment_types": ["temporary_unknown"]},
            {"target_roles": ["Dev"], "notice_period_days": 500},
        ]
        for payload in invalid_cases:
            res = self.client.post(self.url, payload, format="json")
            self.assertEqual(res.status_code, status.HTTP_400_BAD_REQUEST, msg=f"Expected 400 for {payload}")

        # Valid create followed by contradictory partial patch against existing salary_min
        ok_res = self.client.post(self.url, {"target_roles": ["Dev"], "salary_min": 800000}, format="json")
        self.assertEqual(ok_res.status_code, status.HTTP_201_CREATED)
        bad_patch = self.client.patch(self.url, {"salary_max": 400000}, format="json")
        self.assertEqual(bad_patch.status_code, status.HTTP_400_BAD_REQUEST)
