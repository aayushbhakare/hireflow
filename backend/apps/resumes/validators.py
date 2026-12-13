import io
import re
import zipfile
from pathlib import Path

from django.conf import settings
from rest_framework.exceptions import ValidationError

ALLOWED_EXTENSIONS = {
    ".pdf": "pdf",
    ".docx": "docx",
}

ALLOWED_MIME_TYPES = {
    "pdf": {"application/pdf"},
    "docx": {"application/vnd.openxmlformats-officedocument.wordprocessingml.document"},
}

SAFE_CHAR_RE = re.compile(r"[^A-Za-z0-9._ -]+")


def sanitize_filename(raw_name: str) -> str:
    if not raw_name or "\x00" in raw_name:
        raise ValidationError({"file": "Invalid filename."})
    if "/" in raw_name or "\\" in raw_name or ".." in raw_name:
        raise ValidationError({"file": "Filename contains invalid path characters."})

    cleaned = SAFE_CHAR_RE.sub("_", Path(raw_name).name).strip(" .")
    if not cleaned:
        raise ValidationError({"file": "Filename cannot be empty."})
    return cleaned[:255]


def validate_resume_upload(uploaded_file) -> tuple[str, str, bytes]:
    if uploaded_file is None:
        raise ValidationError({"file": "Resume file is required."})

    filename = sanitize_filename(getattr(uploaded_file, "name", ""))
    ext = Path(filename).suffix.lower()
    if ext not in ALLOWED_EXTENSIONS:
        raise ValidationError({"file": "Only PDF and DOCX resume files are supported."})

    file_format = ALLOWED_EXTENSIONS[ext]
    max_bytes = getattr(settings, "RESUME_MAX_UPLOAD_BYTES", 5 * 1024 * 1024)
    size = getattr(uploaded_file, "size", 0)
    if size <= 0:
        raise ValidationError({"file": "Uploaded file is empty."})
    if size > max_bytes:
        raise ValidationError({"file": f"File size exceeds the {max_bytes // (1024 * 1024)} MB limit."})

    content_type = (getattr(uploaded_file, "content_type", "") or "").split(";")[0].strip().lower()
    if content_type not in ALLOWED_MIME_TYPES[file_format]:
        raise ValidationError({"file": f"Invalid MIME type '{content_type or 'unknown'}' for {file_format.upper()}."})

    uploaded_file.seek(0)
    data = uploaded_file.read(max_bytes + 1)
    uploaded_file.seek(0)
    if len(data) == 0:
        raise ValidationError({"file": "Uploaded file is empty."})
    if len(data) > max_bytes:
        raise ValidationError({"file": f"File size exceeds the {max_bytes // (1024 * 1024)} MB limit."})

    _validate_signature(data, file_format)
    return filename, file_format, data


def _validate_signature(data: bytes, file_format: str) -> None:
    if file_format == "pdf":
        if not data[:1024].lstrip().startswith(b"%PDF-"):
            raise ValidationError({"file": "File content does not match a valid PDF document."})
        return

    if not data.startswith(b"PK\x03\x04"):
        raise ValidationError({"file": "File content does not match a valid DOCX archive."})
    try:
        with zipfile.ZipFile(io.BytesIO(data)) as archive:
            names = set(archive.namelist())
    except zipfile.BadZipFile as exc:
        raise ValidationError({"file": "Uploaded DOCX file is corrupted or unreadable."}) from exc

    if "[Content_Types].xml" not in names or not any(n.startswith("word/") for n in names):
        raise ValidationError({"file": "Uploaded archive is not a valid DOCX document."})
    if "word/vbaProject.bin" in names:
        raise ValidationError({"file": "Macro-enabled documents are not supported."})
