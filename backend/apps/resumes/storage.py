import json
import os
import urllib.error
import urllib.parse
import urllib.request
import uuid
from pathlib import Path, PurePosixPath

from django.conf import settings


class ResumeStorageError(Exception):
    pass


def build_storage_key(user_id: int, file_format: str) -> str:
    return f"users/{user_id}/resumes/{uuid.uuid4()}.{file_format}"


def _validate_storage_key(key: str) -> str:
    if not key or key.startswith(("/", "\\")) or "\\" in key or "\x00" in key:
        raise ResumeStorageError("Invalid storage key path.")
    parts = PurePosixPath(key).parts
    if not parts or ".." in parts or "." in parts:
        raise ResumeStorageError("Invalid storage key path.")
    return key


class LocalResumeStorage:
    backend_name = "local"

    def __init__(self, root: Path):
        self.root = Path(root).resolve()

    def _resolve_path(self, key: str) -> Path:
        _validate_storage_key(key)
        candidate = (self.root / key).resolve()
        if not candidate.is_relative_to(self.root):
            raise ResumeStorageError("Invalid storage key path.")
        return candidate

    def save(self, key: str, data: bytes, content_type: str) -> None:
        target = self._resolve_path(key)
        try:
            target.parent.mkdir(parents=True, exist_ok=True)
            os.chmod(self.root, 0o700)
            target.write_bytes(data)
            os.chmod(target, 0o600)
        except OSError as exc:
            raise ResumeStorageError("Failed to save resume file to local storage.") from exc

    def read(self, key: str) -> bytes:
        target = self._resolve_path(key)
        try:
            if not target.is_file():
                raise ResumeStorageError("Stored resume file not found.")
            return target.read_bytes()
        except OSError as exc:
            raise ResumeStorageError("Failed to read resume file from local storage.") from exc

    def delete(self, key: str) -> None:
        target = self._resolve_path(key)
        try:
            if target.is_file():
                target.unlink()
        except OSError as exc:
            raise ResumeStorageError("Failed to delete resume file from local storage.") from exc


class SupabaseResumeStorage:
    backend_name = "supabase"
    MAX_SIGNED_URL_EXPIRY_SECONDS = 300

    def __init__(self, url: str, service_role_key: str, bucket: str):
        clean_url = url.strip().rstrip("/")
        parsed = urllib.parse.urlparse(clean_url)
        if parsed.scheme != "https" or not parsed.netloc:
            raise ResumeStorageError("Supabase Storage URL must use HTTPS.")
        if not service_role_key or not bucket:
            raise ResumeStorageError("Supabase Storage credentials are incomplete.")
        self.base_url = clean_url
        self._netloc = parsed.netloc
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
        clean_key = _validate_storage_key(key)
        encoded_bucket = urllib.parse.quote(self.bucket, safe="")
        encoded_key = urllib.parse.quote(clean_key, safe="/")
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
        if type(expires_in) is not int or not (1 <= expires_in <= self.MAX_SIGNED_URL_EXPIRY_SECONDS):
            raise ResumeStorageError(
                f"Signed URL expiry must be between 1 and {self.MAX_SIGNED_URL_EXPIRY_SECONDS} seconds."
            )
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

        signed_path = (body.get("signedURL") or "").strip()
        if not signed_path:
            raise ResumeStorageError("Supabase Storage did not return a signed URL.")
        if signed_path.startswith("http"):
            parsed = urllib.parse.urlparse(signed_path)
            if parsed.scheme != "https" or parsed.netloc != self._netloc:
                raise ResumeStorageError("Supabase Storage returned an unexpected signed URL host.")
            return signed_path
        normalized = signed_path if signed_path.startswith("/") else f"/{signed_path}"
        return f"{self.base_url}/storage/v1{normalized}"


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
