import json
import os
import urllib.error
import urllib.parse
import urllib.request
import uuid
from pathlib import Path

from django.conf import settings


class ResumeStorageError(Exception):
    pass


def build_storage_key(user_id: int, file_format: str) -> str:
    return f"users/{user_id}/resumes/{uuid.uuid4()}.{file_format}"


class LocalResumeStorage:
    backend_name = "local"

    def __init__(self, root: Path):
        self.root = Path(root).resolve()

    def _resolve_path(self, key: str) -> Path:
        candidate = (self.root / key).resolve()
        if not candidate.is_relative_to(self.root):
            raise ResumeStorageError("Invalid storage key path.")
        return candidate

    def save(self, key: str, data: bytes, content_type: str) -> None:
        target = self._resolve_path(key)
        target.parent.mkdir(parents=True, exist_ok=True)
        os.chmod(self.root, 0o700)
        target.write_bytes(data)
        os.chmod(target, 0o600)

    def read(self, key: str) -> bytes:
        target = self._resolve_path(key)
        if not target.is_file():
            raise ResumeStorageError("Stored resume file not found.")
        return target.read_bytes()

    def delete(self, key: str) -> None:
        target = self._resolve_path(key)
        if target.is_file():
            target.unlink()


class SupabaseResumeStorage:
    backend_name = "supabase"

    def __init__(self, url: str, service_role_key: str, bucket: str):
        self.base_url = url.rstrip("/")
        self.service_role_key = service_role_key
        self.bucket = bucket

    def _headers(self, content_type: str | None = None) -> dict[str, str]:
        headers = {
            "Authorization": f"Bearer {self.service_role_key}",
            "apikey": self.service_role_key,
        }
        if content_type:
            headers["Content-Type"] = content_type
        return headers

    def _object_url(self, key: str, *, prefix: str = "object") -> str:
        encoded_bucket = urllib.parse.quote(self.bucket, safe="")
        encoded_key = urllib.parse.quote(key, safe="/")
        return f"{self.base_url}/storage/v1/{prefix}/{encoded_bucket}/{encoded_key}"

    def save(self, key: str, data: bytes, content_type: str) -> None:
        headers = self._headers(content_type)
        headers["x-upsert"] = "false"
        req = urllib.request.Request(
            self._object_url(key),
            data=data,
            headers=headers,
            method="POST",
        )
        try:
            with urllib.request.urlopen(req, timeout=15):
                return
        except urllib.error.URLError as exc:
            raise ResumeStorageError("Failed to upload resume to Supabase Storage.") from exc

    def read(self, key: str) -> bytes:
        req = urllib.request.Request(
            self._object_url(key, prefix="object/authenticated"),
            headers=self._headers(),
            method="GET",
        )
        try:
            with urllib.request.urlopen(req, timeout=15) as response:
                return response.read()
        except urllib.error.URLError as exc:
            raise ResumeStorageError("Failed to read resume from Supabase Storage.") from exc

    def delete(self, key: str) -> None:
        req = urllib.request.Request(
            self._object_url(key),
            headers=self._headers(),
            method="DELETE",
        )
        try:
            with urllib.request.urlopen(req, timeout=15):
                return
        except urllib.error.HTTPError as exc:
            if exc.code == 404:
                return
            raise ResumeStorageError("Failed to delete resume from Supabase Storage.") from exc
        except urllib.error.URLError as exc:
            raise ResumeStorageError("Failed to delete resume from Supabase Storage.") from exc

    def create_signed_url(self, key: str, expires_in: int = 60) -> str:
        payload = json.dumps({"expiresIn": expires_in}).encode("utf-8")
        req = urllib.request.Request(
            self._object_url(key, prefix="object/sign"),
            data=payload,
            headers=self._headers("application/json"),
            method="POST",
        )
        try:
            with urllib.request.urlopen(req, timeout=15) as response:
                body = json.loads(response.read().decode("utf-8"))
        except (urllib.error.URLError, json.JSONDecodeError) as exc:
            raise ResumeStorageError("Failed to generate signed URL.") from exc

        signed_path = body.get("signedURL") or ""
        if not signed_path:
            raise ResumeStorageError("Supabase Storage did not return a signed URL.")
        if signed_path.startswith("http"):
            return signed_path
        return f"{self.base_url}/storage/v1{signed_path}"


def get_resume_storage(backend_name: str | None = None):
    supabase_url = getattr(settings, "SUPABASE_URL", "")
    supabase_key = getattr(settings, "SUPABASE_SERVICE_ROLE_KEY", "")
    supabase_bucket = getattr(settings, "SUPABASE_STORAGE_BUCKET", "")
    supabase_configured = bool(supabase_url and supabase_key and supabase_bucket)

    target = backend_name or ("supabase" if supabase_configured else "local")
    if target == "supabase":
        if not supabase_configured:
            raise ResumeStorageError("Supabase Storage credentials are not configured.")
        return SupabaseResumeStorage(supabase_url, supabase_key, supabase_bucket)

    return LocalResumeStorage(getattr(settings, "PRIVATE_STORAGE_ROOT"))
