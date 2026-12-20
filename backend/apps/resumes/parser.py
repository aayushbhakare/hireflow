import io
import re
from datetime import date

import docx
import pymupdf

from .validators import validate_docx_archive

PARSER_VERSION = "deterministic-v1"
MAX_PDF_PAGES = 50
MAX_EXTRACTED_TEXT_CHARS = 250_000

EMAIL_RE = re.compile(r"\b[A-Za-z0-9._%+-]+@[A-Za-z0-9.-]+\.[A-Za-z]{2,}\b")
PHONE_RE = re.compile(r"(?<!\d)(?:\+?\d{1,3}[\s.-]?)?(?:\(?\d{2,5}\)?[\s.-]?)\d{3,5}[\s.-]?\d{4,5}(?!\d)")
LINKEDIN_RE = re.compile(r"(?:https?://)?(?:[a-z0-9-]+\.)*linkedin\.com/in/[A-Za-z0-9_.-]+/?", re.IGNORECASE)
GITHUB_RE = re.compile(r"(?:https?://)?(?:www\.)?github\.com/[A-Za-z0-9_.-]+/?", re.IGNORECASE)
BULLET_PREFIX_RE = re.compile(r"^\s*[-*•▪◦‣–—]+\s*")
GRADE_RE = re.compile(
    r"(?:CGPA|GPA)\s*[:\-]?\s*(\d+(?:\.\d+)?(?:\s*/\s*\d+(?:\.\d+)?)?)|(\d{1,3}(?:\.\d+)?%)",
    re.IGNORECASE,
)
DEGREE_HINT_RE = re.compile(
    r"\b(?:b\.?tech|b\.?e\.?|b\.?sc|b\.?c\.?a|m\.?tech|m\.?e\.?|m\.?sc|m\.?c\.?a|m\.?b\.?a|bachelor|master|ph\.?d|diploma|associate)\b",
    re.IGNORECASE,
)

MONTH_MAP = {
    "jan": 1, "january": 1,
    "feb": 2, "february": 2,
    "mar": 3, "march": 3,
    "apr": 4, "april": 4,
    "may": 5,
    "jun": 6, "june": 6,
    "jul": 7, "july": 7,
    "aug": 8, "august": 8,
    "sep": 9, "sept": 9, "september": 9,
    "oct": 10, "october": 10,
    "nov": 11, "november": 11,
    "dec": 12, "december": 12,
}

DATE_RANGE_RE = re.compile(
    r"((?:jan|feb|mar|apr|may|jun|jul|aug|sep|sept|oct|nov|dec)[a-z]*\.?\s+\d{4}|\d{4}-\d{2}|\d{4})"
    r"\s*(?:-|–|—|to)\s*"
    r"(present|current|ongoing|(?:jan|feb|mar|apr|may|jun|jul|aug|sep|sept|oct|nov|dec)[a-z]*\.?\s+\d{4}|\d{4}-\d{2}|\d{4})",
    re.IGNORECASE,
)

SECTION_ALIASES = {
    "summary": "summary",
    "professional summary": "summary",
    "profile": "summary",
    "about": "summary",
    "about me": "summary",
    "objective": "summary",
    "career objective": "summary",
    "education": "education",
    "academic background": "education",
    "academic qualifications": "education",
    "qualifications": "education",
    "technical skills": "technical_skills",
    "tech stack": "technical_skills",
    "technologies": "technical_skills",
    "programming languages": "technical_skills",
    "tools and technologies": "technical_skills",
    "tools & technologies": "technical_skills",
    "skills": "skills",
    "core competencies": "skills",
    "key skills": "skills",
    "competencies": "skills",
    "soft skills": "non_technical_skills",
    "non-technical skills": "non_technical_skills",
    "non technical skills": "non_technical_skills",
    "interpersonal skills": "non_technical_skills",
    "experience": "experience",
    "work experience": "experience",
    "professional experience": "experience",
    "employment": "experience",
    "employment history": "experience",
    "work history": "experience",
    "internships": "internships",
    "internship": "internships",
    "internship experience": "internships",
    "projects": "projects",
    "personal projects": "projects",
    "academic projects": "projects",
    "key projects": "projects",
    "certifications": "certifications",
    "certificates": "certifications",
    "licenses & certifications": "certifications",
    "licenses and certifications": "certifications",
    "languages": "languages",
    "spoken languages": "languages",
}

NON_TECHNICAL_SKILLS = {
    "communication",
    "leadership",
    "teamwork",
    "problem solving",
    "problem-solving",
    "time management",
    "project management",
    "public speaking",
    "adaptability",
    "collaboration",
    "mentoring",
    "negotiation",
    "agile",
    "scrum",
    "presentation",
    "critical thinking",
    "stakeholder management",
    "analytical thinking",
}

LANGUAGE_PROFICIENCY_HINTS = {
    "native": "native",
    "mother tongue": "native",
    "bilingual": "native",
    "fluent": "fluent",
    "proficient": "fluent",
    "c2": "fluent",
    "c1": "fluent",
    "conversational": "conversational",
    "intermediate": "conversational",
    "working": "conversational",
    "b2": "conversational",
    "b1": "conversational",
    "basic": "basic",
    "beginner": "basic",
    "elementary": "basic",
    "a2": "basic",
    "a1": "basic",
}


class ResumeExtractionError(Exception):
    pass


def extract_text(file_bytes: bytes, file_format: str) -> str:
    if file_format == "pdf":
        return _extract_pdf_text(file_bytes)
    if file_format == "docx":
        return _extract_docx_text(file_bytes)
    raise ResumeExtractionError(f"Unsupported resume format: {file_format}")


def _extract_pdf_text(file_bytes: bytes) -> str:
    try:
        with pymupdf.open(stream=file_bytes, filetype="pdf") as doc:
            if doc.needs_pass:
                raise ResumeExtractionError("Encrypted or password-protected PDF files are not supported.")
            if doc.page_count > MAX_PDF_PAGES:
                raise ResumeExtractionError(f"PDF exceeds the maximum supported limit of {MAX_PDF_PAGES} pages.")
            chunks: list[str] = []
            total_chars = 0
            for page in doc:
                page_text = page.get_text("text") or ""
                total_chars += len(page_text)
                if total_chars > MAX_EXTRACTED_TEXT_CHARS:
                    raise ResumeExtractionError("Extracted PDF text exceeds maximum supported size.")
                chunks.append(page_text)
            text = "\n".join(chunks).strip()
    except ResumeExtractionError:
        raise
    except Exception as exc:
        raise ResumeExtractionError("Failed to read PDF document.") from exc

    if not text:
        raise ResumeExtractionError("No extractable text found in PDF document.")
    return text


def _extract_docx_text(file_bytes: bytes) -> str:
    try:
        validate_docx_archive(file_bytes)
    except ValueError as exc:
        raise ResumeExtractionError(str(exc)) from exc

    try:
        document = docx.Document(io.BytesIO(file_bytes))
    except Exception as exc:
        raise ResumeExtractionError("Failed to read DOCX document.") from exc

    lines: list[str] = []
    total_chars = 0

    def _add_line(text: str) -> None:
        nonlocal total_chars
        total_chars += len(text)
        if total_chars > MAX_EXTRACTED_TEXT_CHARS:
            raise ResumeExtractionError("Extracted DOCX text exceeds maximum supported size.")
        lines.append(text)

    for section in document.sections:
        for para in section.header.paragraphs:
            text = para.text.strip()
            if text:
                _add_line(text)

    for para in document.paragraphs:
        text = para.text.strip()
        if text:
            _add_line(text)

    for table in document.tables:
        for row in table.rows:
            seen_cells: list[str] = []
            for cell in row.cells:
                cell_text = " ".join(cell.text.split())
                if cell_text and (not seen_cells or seen_cells[-1] != cell_text):
                    seen_cells.append(cell_text)
            if seen_cells:
                _add_line(" | ".join(seen_cells))

    combined = "\n".join(lines).strip()
    if not combined:
        raise ResumeExtractionError("No extractable text found in DOCX document.")
    return combined


def _normalize_url(raw: str) -> str:
    url = raw.strip().rstrip(".,;")
    if not url:
        return ""
    if not url.startswith(("http://", "https://")):
        return f"https://{url}"
    return url


def _detect_section(line: str) -> str | None:
    cleaned = line.strip().rstrip(":").strip().lower()
    cleaned = re.sub(r"\s+", " ", cleaned)
    return SECTION_ALIASES.get(cleaned)


def _split_sections(lines: list[str]) -> tuple[list[str], dict[str, list[str]]]:
    header_lines: list[str] = []
    sections: dict[str, list[str]] = {}
    current_section: str | None = None

    for raw in lines:
        stripped = raw.strip()
        heading = _detect_section(stripped) if len(stripped) <= 50 else None
        if heading is not None:
            current_section = heading
            sections.setdefault(current_section, [])
            continue
        if current_section is None:
            header_lines.append(raw)
        else:
            sections[current_section].append(raw)

    return header_lines, sections


def _parse_single_date(token: str) -> str | None:
    text = token.strip().rstrip(".")
    if re.fullmatch(r"\d{4}-\d{2}", text):
        year, month = map(int, text.split("-"))
        if 1 <= year <= 9999 and 1 <= month <= 12:
            return date(year, month, 1).isoformat()
    match = re.fullmatch(r"([A-Za-z]+)\.?\s+(\d{4})", text)
    if match:
        year = int(match.group(2))
        month = MONTH_MAP.get(match.group(1).lower())
        if month and 1 <= year <= 9999:
            return date(year, month, 1).isoformat()
    return None


def _extract_date_range(text: str) -> dict:
    match = DATE_RANGE_RE.search(text)
    if not match:
        return {"start_date": None, "end_date": None, "is_current": False, "date_text": "", "remainder": text}

    start_raw, end_raw = match.group(1), match.group(2)
    start_iso = _parse_single_date(start_raw)
    is_current = end_raw.strip().lower() in {"present", "current", "ongoing"}
    end_iso = None if is_current else _parse_single_date(end_raw)
    remainder = (text[: match.start()] + " " + text[match.end() :]).strip(" |,-–—")
    return {
        "start_date": start_iso,
        "end_date": end_iso,
        "is_current": is_current,
        "date_text": match.group(0).strip(),
        "remainder": remainder,
    }


def _extract_personal(header_lines: list[str], full_text: str, uncertain: list[dict]) -> dict:
    top_text = "\n".join(header_lines) if header_lines else full_text[:1000]
    email_match = EMAIL_RE.search(top_text) or EMAIL_RE.search(full_text)
    email = email_match.group(0).lower() if email_match else ""

    phone = ""
    for candidate in PHONE_RE.findall(top_text):
        digits = [ch for ch in candidate if ch.isdigit()]
        if 8 <= len(digits) <= 15:
            phone = " ".join(candidate.split())
            break

    linkedin_match = LINKEDIN_RE.search(full_text)
    github_match = GITHUB_RE.search(full_text)

    name = ""
    for line in header_lines[:6]:
        candidate = line.split("|", 1)[0].strip() if "|" in line and "@" not in line.split("|", 1)[0] else line
        clean = BULLET_PREFIX_RE.sub("", candidate).strip()
        if not clean or "@" in clean or "http" in clean.lower():
            continue
        if any(ch.isdigit() for ch in clean):
            continue
        words = clean.split()
        if 2 <= len(words) <= 4 and len(clean) <= 60 and all(re.match(r"^[A-Za-z.'-]+$", w) for w in words):
            name = clean
            break

    location = ""
    loc_label = re.search(r"(?:location|address|based in)\s*[:\-]\s*([^\n|]+)", top_text, re.IGNORECASE)
    if loc_label:
        location = loc_label.group(1).strip()
    else:
        for line in header_lines[:10]:
            for part in re.split(r"[|•]", line):
                token = part.strip()
                if not token or "@" in token or "http" in token.lower():
                    continue
                if re.search(r"\b[A-Za-z .'-]+,\s*[A-Za-z .'-]{2,}\b", token) and not any(ch.isdigit() for ch in token):
                    location = token
                    uncertain.append({"field": "location", "reason": "Inferred from header text; verify city/country."})
                    break
            if location:
                break

    if not name and header_lines:
        first_clean = header_lines[0].strip()
        if first_clean and "@" not in first_clean and len(first_clean) <= 60 and not any(ch.isdigit() for ch in first_clean):
            name = first_clean
            uncertain.append({"field": "full_name", "reason": "Name format was atypical; please confirm."})

    return {
        "full_name": name,
        "contact_email": email,
        "phone": phone,
        "location": location,
        "linkedin_url": _normalize_url(linkedin_match.group(0)) if linkedin_match else "",
        "github_url": _normalize_url(github_match.group(0)) if github_match else "",
    }


def _group_blocks(lines: list[str]) -> list[list[str]]:
    blocks: list[list[str]] = []
    current: list[str] = []
    for raw in lines:
        stripped = raw.strip()
        if not stripped:
            if current:
                blocks.append(current)
                current = []
            continue
        current.append(stripped)
    if current:
        blocks.append(current)
    return blocks


def _split_skill_tokens(lines: list[str]) -> list[str]:
    tokens: list[str] = []
    seen: set[str] = set()
    for line in lines:
        cleaned = BULLET_PREFIX_RE.sub("", line).strip()
        if not cleaned:
            continue
        if ":" in cleaned and cleaned.index(":") < 30:
            cleaned = cleaned.split(":", 1)[1]
        for part in re.split(r"[,|;•]+", cleaned):
            item = part.strip()
            if item and len(item) <= 80 and item.lower() not in seen:
                seen.add(item.lower())
                tokens.append(item)
    return tokens


def _parse_skills(sections: dict[str, list[str]]) -> tuple[list[str], list[str]]:
    tech: list[str] = []
    non_tech: list[str] = []
    seen_tech: set[str] = set()
    seen_non_tech: set[str] = set()

    for item in _split_skill_tokens(sections.get("technical_skills", [])):
        if item.lower() not in seen_tech:
            seen_tech.add(item.lower())
            tech.append(item)

    for item in _split_skill_tokens(sections.get("non_technical_skills", [])):
        if item.lower() not in seen_non_tech:
            seen_non_tech.add(item.lower())
            non_tech.append(item)

    for item in _split_skill_tokens(sections.get("skills", [])):
        key = item.lower()
        if key in NON_TECHNICAL_SKILLS:
            if key not in seen_non_tech:
                seen_non_tech.add(key)
                non_tech.append(item)
        elif key not in seen_tech:
            seen_tech.add(key)
            tech.append(item)

    return tech, non_tech


def _parse_education(lines: list[str], uncertain: list[dict]) -> list[dict]:
    entries: list[dict] = []
    for block in _group_blocks(lines):
        joined = " ".join(block)
        date_info = _extract_date_range(joined)
        grade_match = GRADE_RE.search(joined)
        grade = (grade_match.group(1) or grade_match.group(2)).strip() if grade_match else ""

        header = BULLET_PREFIX_RE.sub("", block[0]).strip()
        header = DATE_RANGE_RE.sub("", header).strip(" |,-–—")
        parts = [p.strip() for p in re.split(r"\s*[|—–]\s*|\s+-\s+|\s+at\s+", header) if p.strip()]

        degree = ""
        institution = ""
        field_of_study = ""

        for part in parts:
            if DEGREE_HINT_RE.search(part) and not degree:
                degree = part
            elif not institution:
                institution = part

        if not degree and len(block) > 1:
            second = DATE_RANGE_RE.sub("", BULLET_PREFIX_RE.sub("", block[1])).strip(" |,-–—")
            if DEGREE_HINT_RE.search(second):
                degree = second
            elif not institution:
                institution = second

        if " in " in degree.lower():
            idx = degree.lower().index(" in ")
            field_of_study = degree[idx + 4 :].strip(" ,.")
            degree = degree[:idx].strip(" ,.")

        if not institution and not degree:
            institution = header
            uncertain.append({"field": "education", "reason": f"Could not separate degree and institution for '{header[:60]}'."})
        elif not degree or not institution:
            uncertain.append({"field": "education", "reason": "Education entry is missing institution or degree."})

        if date_info["date_text"] and date_info["start_date"] is None:
            uncertain.append({"field": "education.dates", "reason": f"Partial education dates '{date_info['date_text']}' require manual confirmation."})

        entries.append(
            {
                "institution": institution[:200],
                "degree": degree[:150],
                "field_of_study": field_of_study[:150],
                "start_date": date_info["start_date"],
                "end_date": date_info["end_date"],
                "is_current": date_info["is_current"],
                "grade": grade[:50],
                "date_text": date_info["date_text"],
            }
        )
    return entries


def _parse_work_blocks(lines: list[str], section_label: str, uncertain: list[dict]) -> tuple[list[dict], list[dict]]:
    work_items: list[dict] = []
    intern_items: list[dict] = []

    for block in _group_blocks(lines):
        first_line = BULLET_PREFIX_RE.sub("", block[0]).strip()
        date_info = _extract_date_range(first_line)
        header_clean = date_info["remainder"] or first_line

        if not date_info["date_text"] and len(block) > 1:
            second_date = _extract_date_range(block[1])
            if second_date["date_text"]:
                date_info = second_date

        role_title = ""
        company_name = ""
        location = ""

        at_match = re.match(r"^(?P<role>.+?)\s+at\s+(?P<company>.+)$", header_clean, re.IGNORECASE)
        if at_match:
            role_title = at_match.group("role").strip()
            company_name = at_match.group("company").strip()
        else:
            parts = [p.strip() for p in re.split(r"\s*[|—–]\s*|\s+-\s+", header_clean) if p.strip()]
            if len(parts) >= 2:
                role_title = parts[0]
                company_name = parts[1]
                if len(parts) >= 3:
                    location = parts[2]
            else:
                role_title = header_clean

        if not company_name and len(block) > 1:
            candidate_line = _extract_date_range(BULLET_PREFIX_RE.sub("", block[1])).get("remainder", "").strip()
            if candidate_line and not block[1].lstrip().startswith(("-", "*", "•")):
                company_name = candidate_line
                desc_lines = block[2:]
            else:
                desc_lines = block[1:]
        else:
            desc_lines = block[1:]

        description = "\n".join(BULLET_PREFIX_RE.sub("", line).strip() for line in desc_lines if line.strip())

        if not company_name or not role_title:
            uncertain.append({"field": section_label, "reason": f"Could not cleanly separate role and company for '{first_line[:60]}'."})
        if date_info["date_text"] and date_info["start_date"] is None:
            uncertain.append({"field": f"{section_label}.dates", "reason": f"Partial dates '{date_info['date_text']}' require manual confirmation."})

        entry = {
            "company_name": company_name[:200],
            "role_title": role_title[:150],
            "location": location[:150],
            "start_date": date_info["start_date"],
            "end_date": date_info["end_date"],
            "is_current": date_info["is_current"],
            "description": description,
            "date_text": date_info["date_text"],
        }

        if section_label == "internships" or re.search(r"\bintern(?:ship)?\b", role_title, re.IGNORECASE):
            intern_items.append(entry)
        else:
            work_items.append(entry)

    return work_items, intern_items


def _parse_projects(lines: list[str]) -> list[dict]:
    projects: list[dict] = []
    for block in _group_blocks(lines):
        header = BULLET_PREFIX_RE.sub("", block[0]).strip()
        tech_stack: list[str] = []
        title = header

        if "|" in header:
            left, right = header.split("|", 1)
            title = left.strip()
            tech_stack = [t.strip() for t in re.split(r"[,/]+", right) if t.strip()]

        desc_parts: list[str] = []
        for line in block[1:]:
            clean = BULLET_PREFIX_RE.sub("", line).strip()
            stack_match = re.match(r"^(?:tech(?:nologies)?|stack|built with)\s*[:\-]\s*(.+)$", clean, re.IGNORECASE)
            if stack_match:
                tech_stack.extend(t.strip() for t in re.split(r"[,|]+", stack_match.group(1)) if t.strip())
            elif clean:
                desc_parts.append(clean)

        projects.append(
            {
                "title": title[:200],
                "role": "",
                "description": "\n".join(desc_parts),
                "tech_stack": list(dict.fromkeys(tech_stack))[:30],
            }
        )
    return projects


def _parse_certifications(lines: list[str], uncertain: list[dict]) -> list[dict]:
    certs: list[dict] = []
    for raw in lines:
        clean = BULLET_PREFIX_RE.sub("", raw).strip()
        if not clean:
            continue
        parts = [p.strip() for p in re.split(r"\s*[|—–]\s*|\s+-\s+", clean) if p.strip()]
        name = parts[0] if parts else clean
        issuer = parts[1] if len(parts) > 1 else ""
        if not issuer:
            uncertain.append({"field": "certifications", "reason": f"Issuing organization not stated for '{name[:60]}'."})
        certs.append(
            {
                "name": name[:200],
                "issuing_organization": issuer[:200],
                "issue_date": None,
                "date_text": "",
            }
        )
    return certs


def _parse_languages(lines: list[str]) -> list[dict]:
    languages: list[dict] = []
    seen: set[str] = set()
    for raw in lines:
        clean = BULLET_PREFIX_RE.sub("", raw).strip()
        for part in re.split(r"[,|;]+", clean):
            token = part.strip()
            if not token or len(token) > 150:
                continue
            proficiency = ""
            name = token
            match = re.match(r"^([A-Za-z]+(?: +[A-Za-z]+)*)\s*(?:\(([^)]+)\)|[-–:]\s*([A-Za-z0-9 ]+))$", token)
            if match:
                name = match.group(1).strip()
                hint = (match.group(2) or match.group(3) or "").strip().lower()
                proficiency = LANGUAGE_PROFICIENCY_HINTS.get(hint, "")
            if name and len(name) <= 80 and name.lower() not in seen:
                seen.add(name.lower())
                languages.append({"name": name, "proficiency": proficiency or "conversational"})
    return languages


def parse_resume_text(raw_text: str) -> dict:
    lines = [line.rstrip() for line in raw_text.replace("\r\n", "\n").replace("\r", "\n").split("\n")]
    header_lines, sections = _split_sections(lines)
    uncertain: list[dict] = []

    personal = _extract_personal(header_lines, raw_text, uncertain)
    summary = " ".join(line.strip() for line in sections.get("summary", []) if line.strip())
    education = _parse_education(sections.get("education", []), uncertain)
    technical_skills, non_technical_skills = _parse_skills(sections)

    exp_work, exp_interns = _parse_work_blocks(sections.get("experience", []), "experience", uncertain)
    explicit_work, explicit_interns = _parse_work_blocks(sections.get("internships", []), "internships", uncertain)
    experience = exp_work + explicit_work
    internships = exp_interns + explicit_interns

    projects = _parse_projects(sections.get("projects", []))
    certifications = _parse_certifications(sections.get("certifications", []), uncertain)
    languages = _parse_languages(sections.get("languages", []))

    data = {
        "personal": personal,
        "summary": summary,
        "education": education,
        "technical_skills": technical_skills,
        "non_technical_skills": non_technical_skills,
        "experience": experience,
        "internships": internships,
        "projects": projects,
        "certifications": certifications,
        "languages": languages,
    }

    missing_sections: list[str] = []
    for key in ("full_name", "contact_email", "phone", "location"):
        if not personal.get(key):
            missing_sections.append(key)
    for key in (
        "summary",
        "education",
        "technical_skills",
        "non_technical_skills",
        "experience",
        "internships",
        "projects",
        "certifications",
        "languages",
    ):
        if not data.get(key):
            missing_sections.append(key)

    return {
        "data": data,
        "missing_sections": missing_sections,
        "uncertain_fields": uncertain,
    }
