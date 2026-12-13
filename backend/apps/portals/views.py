from django.db import IntegrityError, transaction
from django.shortcuts import get_object_or_404
from rest_framework import status
from rest_framework.permissions import IsAuthenticated
from rest_framework.response import Response
from rest_framework.views import APIView

from .catalog import PORTAL_CATALOG
from .models import PortalConnection
from .serializers import (
    PortalConnectionSerializer,
    PortalConnectionWriteSerializer,
    PortalSessionUploadSerializer,
)
from .services import (
    attach_encrypted_session,
    check_portal_connection,
    disconnect_portal_connection,
    initiate_portal_connection,
)


def _get_user_connection(user, connection_id):
    return get_object_or_404(
        PortalConnection.objects.select_related("preferred_resume"),
        pk=connection_id,
        user=user,
    )


class PortalListCreateView(APIView):
    permission_classes = [IsAuthenticated]

    def get(self, request):
        existing = {
            conn.portal: PortalConnectionSerializer(conn).data
            for conn in PortalConnection.objects.filter(user=request.user).select_related("preferred_resume")
        }
        payload = []
        for entry in PORTAL_CATALOG:
            payload.append(
                {
                    "portal": entry["key"],
                    "name": entry["name"],
                    "website_url": entry["website_url"],
                    "auth_method": entry["auth_method"],
                    "integration_status": entry["integration_status"],
                    "supports_custom_url": entry["supports_custom_url"],
                    "capabilities": entry["capabilities"],
                    "notes": entry["notes"],
                    "connection": existing.get(entry["key"]),
                }
            )
        return Response(payload)

    def post(self, request):
        serializer = PortalConnectionWriteSerializer(data=request.data, context={"request": request})
        serializer.is_valid(raise_exception=True)
        try:
            with transaction.atomic():
                connection = serializer.save(
                    user=request.user,
                    status=PortalConnection.STATUS_PENDING_LOGIN,
                    status_message=(
                        "Connection initiated. Complete user-assisted browser login and verify session before automation."
                    ),
                )
        except IntegrityError:
            return Response({"portal": "A connection record already exists for this portal."}, status=status.HTTP_400_BAD_REQUEST)
        return Response(PortalConnectionSerializer(connection).data, status=status.HTTP_201_CREATED)


class PortalDetailView(APIView):
    permission_classes = [IsAuthenticated]

    def get(self, request, connection_id):
        connection = _get_user_connection(request.user, connection_id)
        return Response(PortalConnectionSerializer(connection).data)

    def patch(self, request, connection_id):
        connection = _get_user_connection(request.user, connection_id)
        serializer = PortalConnectionWriteSerializer(
            connection,
            data=request.data,
            partial=True,
            context={"request": request},
        )
        serializer.is_valid(raise_exception=True)
        serializer.save()
        return Response(PortalConnectionSerializer(connection).data)

    def delete(self, request, connection_id):
        connection = _get_user_connection(request.user, connection_id)
        connection.encrypted_session_data = ""
        connection.delete()
        return Response(status=status.HTTP_204_NO_CONTENT)


class PortalReconnectView(APIView):
    permission_classes = [IsAuthenticated]

    def post(self, request, connection_id):
        connection = _get_user_connection(request.user, connection_id)
        initiate_portal_connection(connection)
        return Response(PortalConnectionSerializer(connection).data)


class PortalDisconnectView(APIView):
    permission_classes = [IsAuthenticated]

    def post(self, request, connection_id):
        connection = _get_user_connection(request.user, connection_id)
        disconnect_portal_connection(connection)
        return Response(PortalConnectionSerializer(connection).data)


class PortalCheckView(APIView):
    permission_classes = [IsAuthenticated]

    def post(self, request, connection_id):
        connection = _get_user_connection(request.user, connection_id)
        check_portal_connection(connection)
        return Response(PortalConnectionSerializer(connection).data)


class PortalSessionView(APIView):
    permission_classes = [IsAuthenticated]

    def post(self, request, connection_id):
        connection = _get_user_connection(request.user, connection_id)
        serializer = PortalSessionUploadSerializer(data=request.data)
        serializer.is_valid(raise_exception=True)
        attach_encrypted_session(connection, serializer.validated_data)
        return Response(PortalConnectionSerializer(connection).data)
