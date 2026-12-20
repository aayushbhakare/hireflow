import logging

from django.conf import settings
from django.conf.urls.static import static
from django.contrib import admin
from django.db import DatabaseError, connection
from django.urls import include, path, re_path
from django.views.generic import TemplateView
from rest_framework.decorators import api_view, permission_classes
from rest_framework.permissions import AllowAny
from rest_framework.response import Response

logger = logging.getLogger(__name__)


@api_view(["GET"])
@permission_classes([AllowAny])
def health(request):
    try:
        with connection.cursor() as cursor:
            cursor.execute("SELECT 1")
    except DatabaseError:
        logger.exception("Database health check failed")
        return Response({"status": "error", "database": "unavailable"}, status=503)
    return Response({"status": "ok", "database": "ok"})


spa_view = TemplateView.as_view(template_name="index.html")

urlpatterns = [
    path("admin/", admin.site.urls),
    path("api/health/", health, name="health"),
    path("api/auth/", include("apps.accounts.urls")),
    path("api/profile/", include("apps.candidates.urls")),
    path("api/resumes/", include("apps.resumes.urls")),
    path("api/preferences/", include("apps.preferences.urls")),
    path("api/portals/", include("apps.portals.urls")),
    path("api/ai/", include("apps.ai.urls")),
    path("api/jobs/", include("apps.jobs.urls")),
    path("api/tailored-resumes/", include("apps.jobs.tailored_urls")),
    path("api/application-preparations/", include("apps.jobs.preparation_urls")),
]

if settings.DEBUG:
    urlpatterns += static(settings.MEDIA_URL, document_root=settings.MEDIA_ROOT)

# Named SPA routes preserve reverse() compatibility while the catch-all supports
# client-side navigation with or without trailing slashes.
urlpatterns += [
    path("", spa_view, name="home"),
    path("landing/", spa_view, name="landing-page"),
    path("login/", spa_view, name="login-page"),
    path("register/", spa_view, name="register-page"),
    path("verify-email/", spa_view, name="verify-email-page"),
    path("forgot-password/", spa_view, name="forgot-password-page"),
    path("reset-password/", spa_view, name="reset-password-page"),
    path("profile/", spa_view, name="profile-page"),
    path("resumes/", spa_view, name="resumes-page"),
    path("preferences/", spa_view, name="preferences-page"),
    path("portals/", spa_view, name="portals-page"),
    path("ai/", spa_view, name="ai-page"),
    path("jobs/discover/", spa_view, name="job-discover-page"),
    path("jobs/batches/", spa_view, name="job-batches-page"),
    path("jobs/<uuid:job_id>/prepare/", spa_view, name="job-prepare-page"),
    path("jobs/analyze/", spa_view, name="job-analysis-page"),
    re_path(r"^(?!api/|admin/|static/|media/).*$", spa_view, name="spa-entry"),
]
