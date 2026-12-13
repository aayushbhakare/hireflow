from django.db import IntegrityError, transaction
from rest_framework import status
from rest_framework.permissions import IsAuthenticated
from rest_framework.response import Response
from rest_framework.views import APIView

from .models import JobPreference
from .serializers import JobPreferenceSerializer


class JobPreferenceView(APIView):
    permission_classes = [IsAuthenticated]

    def get(self, request):
        preference = JobPreference.objects.filter(user=request.user).first()
        if preference is None:
            return Response({"detail": "Job preferences have not been configured yet."}, status=status.HTTP_404_NOT_FOUND)
        return Response(JobPreferenceSerializer(preference).data)

    def post(self, request):
        if JobPreference.objects.filter(user=request.user).exists():
            return Response({"detail": "Job preferences already exist for this user."}, status=status.HTTP_400_BAD_REQUEST)
        serializer = JobPreferenceSerializer(data=request.data)
        serializer.is_valid(raise_exception=True)
        try:
            with transaction.atomic():
                serializer.save(user=request.user)
        except IntegrityError:
            return Response({"detail": "Job preferences already exist for this user."}, status=status.HTTP_400_BAD_REQUEST)
        return Response(serializer.data, status=status.HTTP_201_CREATED)

    def put(self, request):
        return self._update(request, partial=False)

    def patch(self, request):
        return self._update(request, partial=True)

    def _update(self, request, *, partial: bool):
        preference = JobPreference.objects.filter(user=request.user).first()
        if preference is None:
            return Response({"detail": "Job preferences have not been configured yet."}, status=status.HTTP_404_NOT_FOUND)
        serializer = JobPreferenceSerializer(preference, data=request.data, partial=partial)
        serializer.is_valid(raise_exception=True)
        serializer.save()
        return Response(serializer.data)

    def delete(self, request):
        preference = JobPreference.objects.filter(user=request.user).first()
        if preference is None:
            return Response({"detail": "Job preferences have not been configured yet."}, status=status.HTTP_404_NOT_FOUND)
        preference.delete()
        return Response(status=status.HTTP_204_NO_CONTENT)
