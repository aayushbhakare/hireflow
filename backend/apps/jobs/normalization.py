from decimal import Decimal
from difflib import SequenceMatcher
import hashlib
from html import unescape
from html.parser import HTMLParser
import re
from typing import Any

from django.contrib.auth import get_user_model
from django.db import IntegrityError, transaction
from django.utils import timezone

from .models import CanonicalJob, JobSourceListing
from .network import canonicalize_url, resolve_application_destination

User = get_user_model()

WHITESPACE_RE = re.compile(r"[ \t\r\f\v]+")
TITLE_PUNCT_RE = re.compile(r"[^a-z0-9\s]+")

SALARY_RANGE_RE = re.compile(
    r"(?P<cur>INR|USD|EUR|GBP|CAD|AUD|SGD|AED|RS\.?|\$|€|£|₹)?\s*"
    r"(?P<low>\d[\d,]*(?:\.\d+)?)\s*(?P<low_unit>k|lpa|lac|lakhs|m)?\s*"
    r"(?:-|–|—|to)\s*"
    r"(?P<cur2>INR|USD|EUR|GBP|CAD|AUD|SGD|AED|RS\.?|\$|€|£|₹)?\s*"
    r"(?P<high>\d[\d,]*(?:\.\d+)?)\s*(?P<high_unit>k|lpa|lac|lakhs|m)?",
    re.IGNORECASE,
)

SALARY_SINGLE_RE = re.compile(
    r"(?P<cur>INR|USD|EUR|GBP|CAD|AUD|SGD|AED|RS\.?|\$|€|£|₹)\s*"
    r"(?P<val>\d[\d,]*(?:\.\d+)?)\s*(?P<unit>k|lpa|lac|lakhs|m)?|"
    r"(?P<val2>\d[\d,]*(?:\.\d+)?)\s*(?P<unit2>lpa|lac|lakhs)\b",
    re.IGNORECASE,
)

CURRENCY_SYMBOLS = {
    "$": "USD",
    "usd": "USD",
    "€": "EUR",
    "eur": "EUR",
    "£": "GBP",
    "gbp": "GBP",
    "₹": "INR",
    "inr": "INR",
    "rs": "INR",
    "rs.": "INR",
    "cad": "CAD",
    "aud": "AUD",
    "sgd": "SGD",
    "aed": "AED",
}

EXP_RANGE_RE = re.compile(
    r"(\d+(?:\.\d+)?)\s*(?:-|–|—|to)\s*(\d+(?:\.\d+)?)\s*(?:\+\s*)?(?:yrs?|years?)\b",
    re.IGNORECASE,
)
EXP_MIN_RE = re.compile(r"(\d+(?:\.\d+)?)\s*\+\s*(?:yrs?|years?)\b", re.IGNORECASE)

TECH_CATALOG: dict[str, tuple[str, ...]] = {
    "programming_languages": ("Python", "JavaScript", "TypeScript", "Java", "Go", "Rust", "C++", "C#", "Ruby", "PHP", "Kotlin", "Swift", "SQL"),
    "frameworks": ("Django", "FastAPI", "Flask", "React", "Next.js", "Vue", "Angular", "Node.js", "Spring Boot", "Rails", "Express"),
    "databases": ("PostgreSQL", "MySQL", "MongoDB", "Redis", "SQLite", "Elasticsearch", "DynamoDB"),
    "tools": ("Docker", "Kubernetes", "AWS", "GCP", "Azure", "Celery", "Playwright", "Git", "Terraform", "Kafka", "Linux"),
}


class _HTMLTextExtractor(HTMLParser):
    BLOCK_TAGS = {"p", "div", "section", "article", "h1", "h2", "h3", "h4", "h5", "h6", "tr", "br"}

    def __init__(self) -> None:
        super().__init__(convert_charrefs=True)
        self._chunks: list[str] = []
        self._skip_depth = 0

    def handle_starttag(self, tag: str, attrs) -> None:
        lower = tag.lower()
        if lower in {"script", "style", "noscript"}:
            self._skip_depth += 1
            return
        if self._skip_depth:
            return
        if lower == "li":
            self._chunks.append("\n- ")
        elif lower in self.BLOCK_TAGS:
            self._chunks.append("\n")

    def handle_endtag(self, tag: str) -> None:
        lower = tag.lower()
        if lower in {"script", "style", "noscript"} and self._skip_depth:
            self._skip_depth -= 1
            return
        if not self._skip_depth and lower in self.BLOCK_TAGS:
            self._chunks.append("\n")

    def handle_data(self, data: str) -> None:
        if not self._skip_depth:
            self._chunks.append(data)

    def get_text(self) -> str:
        raw = unescape("".join(self._chunks))
        lines = [WHITESPACE_RE.sub(" ", line).strip() for line in raw.replace("\r\n", "\n").splitlines()]
        joined = "\n".join(line for line in lines if line)
        return re.sub(r"\n{3,}", "\n\n", joined).strip()


def html_to_plain_text(raw: str) -> str:
    text = str(raw or "").strip()
    if not text:
        return ""
    if "<" not in text or ">" not in text:
        lines = [WHITESPACE_RE.sub(" ", line).strip() for line in text.replace("\r\n", "\n").splitlines()]
        return "\n".join(line for line in lines if line).strip()
    parser = _HTMLTextExtractor()
    parser.feed(text)
    parser.close()
    return parser.get_text()


def normalize_text_token(value: str) -> str:
    cleaned = TITLE_PUNCT_RE.sub(" ", str(value or "").lower())
    return re.sub(r"\s+", " ", cleaned).strip()


def _scale_amount(raw_num: str, unit: str | None) -> int | None:
    try:
        num = float(raw_num.replace(",", ""))
    except ValueError:
        return None
    u = (unit or "").lower()
    if u == "k":
        num *= 1_000
    elif u in {"lpa", "lac", "lakhs"}:
        num *= 100_000
    elif u == "m":
        num *= 1_000_000
    value = int(round(num))
    return value if 0 < value <= 100_000_000 else None


def parse_salary_info(raw_salary: str | None) -> dict[str, Any]:
    text = WHITESPACE_RE.sub(" ", str(raw_salary or "").replace("\n", " ")).strip()[:160]
    if not text:
        return {"salary_text": "", "salary_min": None, "salary_max": None, "salary_currency": ""}

    match = SALARY_RANGE_RE.search(text)
    if match:
        cur_token = (match.group("cur") or match.group("cur2") or "").lower()
        low_unit = match.group("low_unit") or match.group("high_unit")
        high_unit = match.group("high_unit") or match.group("low_unit")
        currency = CURRENCY_SYMBOLS.get(cur_token, "")
        if not currency and (low_unit or "").lower() in {"lpa", "lac", "lakhs"}:
            currency = "INR"
        low = _scale_amount(match.group("low"), low_unit)
        high = _scale_amount(match.group("high"), high_unit)
        if low is not None and high is not None and low > high:
            low, high = high, low
        return {"salary_text": text, "salary_min": low, "salary_max": high, "salary_currency": currency}

    single = SALARY_SINGLE_RE.search(text)
    if single:
        cur_token = (single.group("cur") or "").lower()
        val_raw = single.group("val") or single.group("val2") or ""
        unit = single.group("unit") or single.group("unit2")
        currency = CURRENCY_SYMBOLS.get(cur_token, "")
        if not currency and (unit or "").lower() in {"lpa", "lac", "lakhs"}:
            currency = "INR"
        amount = _scale_amount(val_raw, unit)
        return {"salary_text": text, "salary_min": amount, "salary_max": amount, "salary_currency": currency}

    return {"salary_text": text, "salary_min": None, "salary_max": None, "salary_currency": ""}


def parse_experience_info(raw_exp: str | None) -> dict[str, Any]:
    text = WHITESPACE_RE.sub(" ", str(raw_exp or "").replace("\n", " ")).strip()[:160]
    if not text:
        return {"experience_text": "", "min_experience_years": None, "max_experience_years": None}

    range_m = EXP_RANGE_RE.search(text)
    if range_m:
        low = Decimal(range_m.group(1))
        high = Decimal(range_m.group(2))
        if low <= high <= Decimal("50"):
            return {"experience_text": text, "min_experience_years": low, "max_experience_years": high}

    min_m = EXP_MIN_RE.search(text)
    if min_m:
        low = Decimal(min_m.group(1))
        if low <= Decimal("50"):
            return {"experience_text": text, "min_experience_years": low, "max_experience_years": None}

    return {"experience_text": text, "min_experience_years": None, "max_experience_years": None}


def normalize_employment_type(raw: str | None) -> str:
    val = str(raw or "").strip().lower().replace("-", "_").replace(" ", "_")
    mapping = {
        "full_time": "full_time",
        "fulltime": "full_time",
        "permanent": "full_time",
        "part_time": "part_time",
        "parttime": "part_time",
        "contract": "contract",
        "contractor": "contract",
        "temporary": "contract",
        "intern": "internship",
        "internship": "internship",
        "freelance": "freelance",
    }
    return mapping.get(val, "unknown")


def normalize_work_arrangement(raw: str | None, *, location_hint: str = "") -> str:
    combined = f"{raw or ''} {location_hint or ''}".lower()
    if "remote" in combined:
        return "remote"
    if "hybrid" in combined:
        return "hybrid"
    if "onsite" in combined or "on-site" in combined or "on site" in combined or "in-office" in combined:
        return "onsite"
    return "unknown"


def normalize_seniority(raw: str | None, *, title_hint: str = "") -> str:
    combined = f"{raw or ''} {title_hint or ''}".lower()
    if re.search(r"\b(intern|fresher|entry[- ]level|graduate)\b", combined):
        return "fresher"
    if re.search(r"\b(junior|jr\.?)\b", combined):
        return "junior"
    if re.search(r"\b(staff|principal|lead)\b", combined):
        return "lead"
    if re.search(r"\b(senior|sr\.?)\b", combined):
        return "senior"
    if re.search(r"\b(manager|director|head of)\b", combined):
        return "manager"
    if re.search(r"\bmid[- ]level\b", combined):
        return "mid"
    return "unknown"


def extract_deterministic_tech_tokens(text: str) -> dict[str, list[str]]:
    cleaned = str(text or "")
    out: dict[str, list[str]] = {}
    for category, tokens in TECH_CATALOG.items():
        matched = []
        for token in tokens:
            pattern = rf"(?<![a-z0-9]){re.escape(token.lower())}(?![a-z0-9])"
            if re.search(pattern, cleaned.lower()):
                matched.append(token)
        out[category] = matched
    return out


def compute_description_hash(description: str) -> str:
    normalized = re.sub(r"\s+", " ", (description or "").strip()).lower()
    return hashlib.sha256(normalized.encode("utf-8")).hexdigest() if normalized else ""


def compute_dedup_fingerprint(*, company: str, title: str, location: str, description_hash: str) -> str:
    norm_company = normalize_text_token(company)
    norm_title = normalize_text_token(title)
    norm_location = normalize_text_token(location)
    if not norm_title or (not norm_company and not description_hash):
        return ""
    raw = f"{norm_company}|{norm_title}|{norm_location}|{description_hash}"
    return hashlib.sha256(raw.encode("utf-8")).hexdigest()


def normalize_raw_job(raw_job, *, follow_destination_redirects: bool = False) -> dict[str, Any]:
    title = WHITESPACE_RE.sub(" ", str(raw_job.title or "")).strip()[:200] or "Untitled Role"
    company = WHITESPACE_RE.sub(" ", str(raw_job.company_name or "")).strip()[:160]
    location = WHITESPACE_RE.sub(" ", str(raw_job.location or "")).strip()[:160]
    description = html_to_plain_text(raw_job.description or "")
    desc_status = CanonicalJob.DESCRIPTION_AVAILABLE if description else CanonicalJob.DESCRIPTION_MISSING
    desc_hash = compute_description_hash(description)

    salary = parse_salary_info(raw_job.salary_text)
    exp = parse_experience_info(raw_job.experience_text or description[:1500])
    employment_type = normalize_employment_type(raw_job.employment_type)
    work_arrangement = raw_job.work_arrangement if raw_job.work_arrangement in {"remote", "hybrid", "onsite"} else normalize_work_arrangement(
        raw_job.work_arrangement, location_hint=location
    )
    seniority = raw_job.seniority if raw_job.seniority in {"fresher", "junior", "mid", "senior", "lead", "manager"} else normalize_seniority(
        raw_job.seniority, title_hint=title
    )

    tech = extract_deterministic_tech_tokens(f"{title}\n{description}") if description else {
        "programming_languages": [],
        "frameworks": [],
        "databases": [],
        "tools": [],
    }
    if getattr(raw_job, "skills", None):
        req_skills = list(dict.fromkeys([str(s).strip()[:80] for s in raw_job.skills if str(s).strip()]))[:25]
    else:
        req_skills = (
            tech["programming_languages"] + tech["frameworks"] + tech["databases"] + tech["tools"]
        )[:25]

    canon_listing_url = canonicalize_url(raw_job.listing_url)
    dest = resolve_application_destination(
        raw_job.listing_url,
        raw_job.application_url,
        source_key=raw_job.source,
        follow_redirects=follow_destination_redirects,
    )

    fingerprint = compute_dedup_fingerprint(
        company=company,
        title=title,
        location=location,
        description_hash=desc_hash,
    )

    return {
        "title": title,
        "normalized_title": normalize_text_token(title),
        "company_name": company,
        "normalized_company": normalize_text_token(company),
        "description": description,
        "description_status": desc_status,
        "description_hash": desc_hash,
        "employment_type": employment_type,
        "seniority": seniority,
        "experience_text": exp["experience_text"],
        "min_experience_years": exp["min_experience_years"],
        "max_experience_years": exp["max_experience_years"],
        "salary_text": salary["salary_text"],
        "salary_min": salary["salary_min"],
        "salary_max": salary["salary_max"],
        "salary_currency": salary["salary_currency"],
        "work_arrangement": work_arrangement,
        "location": location,
        "normalized_location": normalize_text_token(location),
        "industry": str(raw_job.industry or "").strip()[:120],
        "programming_languages": tech["programming_languages"],
        "frameworks": tech["frameworks"],
        "databases": tech["databases"],
        "tools": tech["tools"],
        "required_skills": req_skills,
        "preferred_skills": [],
        "education_requirements": [],
        "certifications": [],
        "primary_source": raw_job.source,
        "canonical_url": canon_listing_url,
        "source_updated_at": raw_job.source_updated_at,
        "published_at": raw_job.published_at,
        "application_deadline": raw_job.application_deadline,
        "application_url": dest["application_url"],
        "destination_type": dest["destination_type"],
        "destination_source": dest["destination_source"],
        "destination_connector": dest["destination_connector"],
        "redirect_chain": dest["redirect_chain"],
        "destination_verified_at": dest["verified_at"],
        "dedup_fingerprint": fingerprint,
        "external_id": str(raw_job.external_id or "").strip()[:160],
        "listing_url": str(raw_job.listing_url or "").strip()[:500],
        "canonical_listing_url": canon_listing_url,
        "raw_metadata": dict(raw_job.raw_metadata or {}),
    }


def _find_matching_source_listing(user, normalized: dict[str, Any]) -> JobSourceListing | None:
    ext_id = normalized["external_id"]
    if ext_id:
        match = (
            JobSourceListing.objects.select_for_update()
            .select_related("canonical_job")
            .filter(user=user, source=normalized["primary_source"], external_id=ext_id)
            .first()
        )
        if match is not None:
            return match
    canon_url = normalized["canonical_listing_url"]
    if canon_url:
        return (
            JobSourceListing.objects.select_for_update()
            .select_related("canonical_job")
            .filter(user=user, source=normalized["primary_source"], canonical_listing_url=canon_url)
            .first()
        )
    return None


def _is_location_compatible(loc_a: str, loc_b: str, *, allow_subset: bool) -> bool:
    if not loc_a or not loc_b:
        return True
    if loc_a == loc_b:
        return True
    if not allow_subset:
        return False
    tokens_a = set(loc_a.split())
    tokens_b = set(loc_b.split())
    return bool(tokens_a and tokens_b and (tokens_a <= tokens_b or tokens_b <= tokens_a))


def _are_descriptions_near_duplicate(desc_a: str, desc_b: str) -> bool:
    a = WHITESPACE_RE.sub(" ", (desc_a or "").strip()).lower()[:4000]
    b = WHITESPACE_RE.sub(" ", (desc_b or "").strip()).lower()[:4000]
    if len(a) < 60 or len(b) < 60:
        return False
    matcher = SequenceMatcher(None, a, b)
    return matcher.quick_ratio() >= 0.85 and matcher.ratio() >= 0.85


def _find_matching_canonical_job(user, normalized: dict[str, Any]) -> CanonicalJob | None:
    app_url = normalized["application_url"]
    if app_url and normalized["destination_type"] in {
        CanonicalJob.DEST_EXTERNAL_ATS,
        CanonicalJob.DEST_EMPLOYER_CAREER,
    }:
        is_exact_ats = normalized["destination_type"] == CanonicalJob.DEST_EXTERNAL_ATS
        candidates = CanonicalJob.objects.select_for_update().filter(user=user, application_url=app_url)
        for cand in candidates:
            # Never merge two distinct locations; allow city/country refinement only on exact ATS posting URLs.
            if not _is_location_compatible(
                cand.normalized_location,
                normalized["normalized_location"],
                allow_subset=is_exact_ats,
            ):
                continue
            if normalized["normalized_title"] and cand.normalized_title and normalized["normalized_title"] == cand.normalized_title:
                return cand
            if normalized["description_hash"] and cand.description_hash == normalized["description_hash"]:
                return cand

    fp = normalized["dedup_fingerprint"]
    if fp:
        exact = CanonicalJob.objects.select_for_update().filter(user=user, dedup_fingerprint=fp).first()
        if exact is not None:
            return exact

    norm_company = normalized["normalized_company"]
    norm_title = normalized["normalized_title"]
    norm_location = normalized["normalized_location"]
    if norm_company and norm_title and normalized["description"]:
        near_candidates = CanonicalJob.objects.select_for_update().filter(
            user=user,
            normalized_company=norm_company,
            normalized_title=norm_title,
            normalized_location=norm_location,
        )
        for cand in near_candidates:
            if _are_descriptions_near_duplicate(cand.description, normalized["description"]):
                return cand
    return None


def _merge_canonical_job(job: CanonicalJob, normalized: dict[str, Any], now) -> bool:
    desc_changed = False
    update_fields = ["last_seen_at", "updated_at"]
    job.last_seen_at = now

    if normalized["description_hash"] and normalized["description_hash"] != job.description_hash:
        job.description = normalized["description"]
        job.description_status = normalized["description_status"]
        job.description_hash = normalized["description_hash"]
        job.dedup_fingerprint = normalized["dedup_fingerprint"] or job.dedup_fingerprint
        job.analysis = None
        update_fields.extend(["description", "description_status", "description_hash", "dedup_fingerprint", "analysis"])
        desc_changed = True

    fill_text_fields = (
        "company_name",
        "normalized_company",
        "salary_text",
        "salary_currency",
        "experience_text",
        "location",
        "normalized_location",
        "industry",
        "application_url",
        "destination_source",
        "destination_connector",
    )
    for field_name in fill_text_fields:
        if not getattr(job, field_name) and normalized[field_name]:
            setattr(job, field_name, normalized[field_name])
            update_fields.append(field_name)

    for enum_field in ("employment_type", "seniority", "work_arrangement", "destination_type"):
        if getattr(job, enum_field) == "unknown" and normalized[enum_field] != "unknown":
            setattr(job, enum_field, normalized[enum_field])
            update_fields.append(enum_field)

    if job.salary_min is None and normalized["salary_min"] is not None:
        job.salary_min = normalized["salary_min"]
        job.salary_max = normalized["salary_max"]
        update_fields.extend(["salary_min", "salary_max"])

    if normalized["source_updated_at"] and (not job.source_updated_at or normalized["source_updated_at"] > job.source_updated_at):
        job.source_updated_at = normalized["source_updated_at"]
        update_fields.append("source_updated_at")

    job.save(update_fields=list(dict.fromkeys(update_fields)))
    return desc_changed


def upsert_normalized_job(user, raw_job, *, follow_destination_redirects: bool = False) -> tuple[str, CanonicalJob, bool]:
    """Deduplicate and persist a discovered job cleanly under concurrency.

    Returns (action, canonical_job, needs_analysis) where action in {"created", "updated", "duplicate"}.
    """
    normalized = normalize_raw_job(raw_job, follow_destination_redirects=follow_destination_redirects)
    now = timezone.now()

    with transaction.atomic():
        User.objects.select_for_update().get(pk=user.pk)

        existing_listing = _find_matching_source_listing(user, normalized)
        if existing_listing is not None:
            job = existing_listing.canonical_job
            desc_changed = _merge_canonical_job(job, normalized, now)
            existing_listing.listing_url = normalized["listing_url"] or existing_listing.listing_url
            existing_listing.application_url = normalized["application_url"] or existing_listing.application_url
            existing_listing.description_hash = normalized["description_hash"] or existing_listing.description_hash
            existing_listing.source_updated_at = normalized["source_updated_at"] or existing_listing.source_updated_at
            existing_listing.raw_metadata = normalized["raw_metadata"]
            existing_listing.last_seen_at = now
            existing_listing.save()
            action = "updated" if desc_changed else "duplicate"
            needs_analysis = desc_changed or (job.description_status == CanonicalJob.DESCRIPTION_AVAILABLE and job.analysis_id is None)
            return action, job, needs_analysis

        matched_job = _find_matching_canonical_job(user, normalized)
        if matched_job is not None:
            desc_changed = _merge_canonical_job(matched_job, normalized, now)
            try:
                with transaction.atomic():
                    JobSourceListing.objects.create(
                        user=user,
                        canonical_job=matched_job,
                        source=normalized["primary_source"],
                        external_id=normalized["external_id"],
                        listing_url=normalized["listing_url"],
                        canonical_listing_url=normalized["canonical_listing_url"],
                        application_url=normalized["application_url"],
                        raw_metadata=normalized["raw_metadata"],
                        description_hash=normalized["description_hash"],
                        published_at=normalized["published_at"],
                        source_updated_at=normalized["source_updated_at"],
                        last_seen_at=now,
                    )
            except IntegrityError:
                pass
            action = "updated" if desc_changed else "duplicate"
            needs_analysis = desc_changed or (
                matched_job.description_status == CanonicalJob.DESCRIPTION_AVAILABLE and matched_job.analysis_id is None
            )
            return action, matched_job, needs_analysis

        job = CanonicalJob.objects.create(
            user=user,
            title=normalized["title"],
            normalized_title=normalized["normalized_title"],
            company_name=normalized["company_name"],
            normalized_company=normalized["normalized_company"],
            description=normalized["description"],
            description_status=normalized["description_status"],
            description_hash=normalized["description_hash"],
            employment_type=normalized["employment_type"],
            seniority=normalized["seniority"],
            experience_text=normalized["experience_text"],
            min_experience_years=normalized["min_experience_years"],
            max_experience_years=normalized["max_experience_years"],
            salary_text=normalized["salary_text"],
            salary_min=normalized["salary_min"],
            salary_max=normalized["salary_max"],
            salary_currency=normalized["salary_currency"],
            work_arrangement=normalized["work_arrangement"],
            location=normalized["location"],
            normalized_location=normalized["normalized_location"],
            industry=normalized["industry"],
            programming_languages=normalized["programming_languages"],
            frameworks=normalized["frameworks"],
            databases=normalized["databases"],
            tools=normalized["tools"],
            required_skills=normalized["required_skills"],
            preferred_skills=normalized["preferred_skills"],
            education_requirements=normalized["education_requirements"],
            certifications=normalized["certifications"],
            primary_source=normalized["primary_source"],
            canonical_url=normalized["canonical_url"],
            last_seen_at=now,
            source_updated_at=normalized["source_updated_at"],
            published_at=normalized["published_at"],
            application_deadline=normalized["application_deadline"],
            application_url=normalized["application_url"],
            destination_type=normalized["destination_type"],
            destination_source=normalized["destination_source"],
            destination_connector=normalized["destination_connector"],
            redirect_chain=normalized["redirect_chain"],
            destination_verified_at=normalized["destination_verified_at"],
            dedup_fingerprint=normalized["dedup_fingerprint"],
        )
        JobSourceListing.objects.create(
            user=user,
            canonical_job=job,
            source=normalized["primary_source"],
            external_id=normalized["external_id"],
            listing_url=normalized["listing_url"],
            canonical_listing_url=normalized["canonical_listing_url"],
            application_url=normalized["application_url"],
            raw_metadata=normalized["raw_metadata"],
            description_hash=normalized["description_hash"],
            published_at=normalized["published_at"],
            source_updated_at=normalized["source_updated_at"],
            last_seen_at=now,
        )
        return "created", job, job.description_status == CanonicalJob.DESCRIPTION_AVAILABLE
