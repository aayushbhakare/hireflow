from rest_framework.permissions import IsAuthenticated
from rest_framework.response import Response
from rest_framework.views import APIView

from .models import AIUsageRecord
from .prompts import PROMPT_REGISTRY
from .serializers import AIUsageRecordSerializer
from .service import AIService


class AIStatusView(APIView):
    permission_classes = [IsAuthenticated]

    def get(self, request):
        service = AIService()
        recent = AIUsageRecord.objects.filter(user=request.user)[:15]
        return Response(
            {
                "providers": service.get_provider_status(),
                "usage": service.get_usage_summary(user=request.user),
                "registered_prompts": [
                    {"name": name, "version": version, "allow_fallback": tmpl.allow_fallback, "cacheable": tmpl.cacheable}
                    for (name, version), tmpl in sorted(PROMPT_REGISTRY.items())
                ],
                "recent_requests": AIUsageRecordSerializer(recent, many=True).data,
            }
        )
