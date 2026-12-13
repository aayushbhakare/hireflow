import io
import re
import zipfile
from pathlib import Path, PurePosixPath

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
MAX_DOCX_ENTRIES = 1000
MAX_DOCX_UNCOMPRESSED_BYTES = 25 * 1024 * 1024
MAX_DOCX_COMPRESSION_RATIO = 100
MIN_RATIO_CHECK_BYTES = 256 * 1024


def validate_docx_archive(data: bytes) -> None:
    if not data.startswith(b"PK\x03\x04"):
        raise ValueError("File content does not match a valid DOCX archive.")
    try:
        with zipfile.ZipFile(io.BytesIO(data)) as archive:
            infos = archive.infolist()
            if len(infos) > MAX_DOCX_ENTRIES:
                raise ValueError("DOCX archive contains too many entries.")

            names = {info.filename for info in infos}
            if "[Content_Types].xml" not in names or not any(n.startswith("word/") for n in names):
                raise ValueError("Uploaded archive is not a valid DOCX document.")
            if "word/vbaProject.bin" in names:
                raise ValueError("Macro-enabled documents are not supported.")

            declared_total = 0
            actual_total = 0
            for info in infos:
                if info.flag_bits & 0x1:
                    raise ValueError("Encrypted DOCX archives are not supported.")
                if "\\" in info.filename or info.filename.startswith("/") or ".." in PurePosixPath(info.filename).parts:
                    raise ValueError("DOCX archive contains unsafe entry paths.")
                declared_total += max(info.file_size, 0)
                if declared_total > MAX_DOCX_UNCOMPRESSED_BYTES:
                    raise ValueError("DOCX uncompressed content exceeds maximum allowed size.")
                if info.file_size > MIN_RATIO_CHECK_BYTES and info.file_size > max(info.compress_size, 1) * MAX_DOCX_COMPRESSION_RATIO:
                    raise ValueError("DOCX archive exceeds safe compression ratio limits.")
                if info.is_dir():
                    continue
                with archive.open(info, "r") as entry:
                    while chunk := entry.read(65536):
                        actual_total += len(chunk)
                        if actual_total > MAX_DOCX_UNCOMPRESSED_BYTES:
                            raise ValueError("DOCX uncompressed content exceeds maximum allowed size.")
            if actual_total > MIN_RATIO_CHECK_BYTES and actual_total > max(len(data), 1) * MAX_DOCX_COMPRESSION_RATIO:
                raise ValueError("DOCX archive exceeds safe compression ratio limits.")
    except (zipfile.BadZipFile, NotImplementedError, RuntimeError) as exc:
        raise ValueError("Uploaded DOCX file is corrupted or unreadable.") from exc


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

    try:
        validate_docx_archive(data)
    except ValueError as exc:
        raise ValidationError({"file": str(exc)}) from exc
