import re
from typing import Any

from apps.ai.prompts import PromptTemplate, assert_safe_inputs, register_prompt
from apps.ai.service import AIService
from apps.ai.types import AIServiceError
from apps.candidates.models import CandidateProfile

from .models import ApplicationAnswer, ApplicationFieldMapping, ApplicationPreparation

FORM_FIELD_INTERPRETATION_PROMPT = register_prompt(
    PromptTemplate(
        name="form_field_interpretation",
        version="v1",
        system_instruction=(
            "You map unfamiliar job application form labels onto existing verified HireFlow field keys or "
            "approved screening question keys ONLY. NEVER invent candidate facts, NEVER output guessed personal details, "
            "and NEVER auto-map sensitive legal/work-authorization/background-check questions unless they explicitly match "
            "an already approved sensitive field key in the supplied allowed_keys list. Return valid JSON only."
        ),
        user_template=(
            "Allowed prepared keys (JSON):\n{allowed_keys_json}\n\n"
            "Unfamiliar form labels (JSON):\n{labels_json}\n\n"
            "Return JSON matching schema: "
            "{{\"mappings\": [{{\"label\": \"string\", \"matched_key\": \"string or empty\", \"confidence\": \"high|medium|low\"}}]}}"
        ),
        response_schema={
            "type": "object",
            "required": ["mappings"],
            "properties": {
                "mappings": {"type": "array"},
            },
        },
        allow_fallback=True,
        cacheable=True,
        max_output_tokens=512,
        temperature=0.0,
    )
)

SENSITIVE_LABEL_RE = re.compile(
    r"\b(sponsor(?:ship)?|visa|work authorization|authorized to work|citizenship|right to work|"
    r"background check|criminal|drug screen|veteran|disability|gender|race|ethnicity|eeo|attest|certify|perjury)\b",
    re.IGNORECASE,
)


def _normalize_label(text: str) -> str:
    return re.sub(r"[^a-z0-9]+", " ", (text or "").lower()).strip()


def build_execution_form_bundle(preparation: ApplicationPreparation) -> dict[str, Any]:
    """Assemble sanitized verified fields and approved screening answers for connector form filling."""
    mappings = list(
        ApplicationFieldMapping.objects.filter(preparation=preparation).order_by(
            "display_order", "field_key", "id"
        )
    )
    fields: dict[str, dict[str, Any]] = {}
    for m in mappings:
        val = (m.display_value or "").strip()
        if m.is_sensitive and (not val or not m.is_approved):
            continue
        if m.requires_user_approval and not m.is_approved:
            continue
        fields[m.field_key] = {
            "field_key": m.field_key,
            "field_label": m.field_label,
            "value": val,
            "is_sensitive": bool(m.is_sensitive),
            "is_approved": bool(m.is_approved),
        }

    # Provide derived first_name/last_name and individual verified links cleanly from verified facts.
    full_name = (fields.get("full_name", {}).get("value") or "").strip()
    if full_name:
        parts = full_name.split()
        fields.setdefault("first_name", {"field_key": "first_name", "field_label": "First Name", "value": parts[0], "is_sensitive": False, "is_approved": True})
        if len(parts) > 1:
            fields.setdefault("last_name", {"field_key": "last_name", "field_label": "Last Name", "value": " ".join(parts[1:]), "is_sensitive": False, "is_approved": True})

    profile = CandidateProfile.objects.filter(user=preparation.user, is_verified=True).first()
    if profile is not None:
        for attr, label in (
            ("linkedin_url", "LinkedIn URL"),
            ("github_url", "GitHub URL"),
            ("portfolio_url", "Portfolio URL"),
            ("headline", "Headline"),
        ):
            val = (getattr(profile, attr, "") or "").strip()
            if val:
                fields.setdefault(
                    attr,
                    {"field_key": attr, "field_label": label, "value": val, "is_sensitive": False, "is_approved": True},
                )

    answers = list(
        ApplicationAnswer.objects.filter(preparation=preparation).order_by(
            "display_order", "created_at", "id"
        )
    )
    prepared_answers: list[dict[str, Any]] = []
    for ans in answers:
        text_val = ans.effective_answer
        if not text_val or not ans.is_approved:
            continue
        prepared_answers.append(
            {
                "question_key": ans.question_key,
                "question_text": ans.question_text,
                "answer": text_val,
                "is_sensitive": bool(ans.is_sensitive),
                "is_approved": bool(ans.is_approved),
            }
        )

    return {
        "fields": fields,
        "answers": prepared_answers,
    }


def interpret_unfamiliar_labels(
    *,
    user,
    unfamiliar_labels: list[str],
    bundle: dict[str, Any],
    use_ai: bool = False,
) -> dict[str, str]:
    """Deterministically (and optionally via central AIService) map unfamiliar labels to existing keys only."""
    fields = bundle.get("fields") or {}
    answers = bundle.get("answers") or []
    allowed_keys = list(fields.keys()) + [a["question_key"] for a in answers]
    resolved: dict[str, str] = {}
    remaining: list[str] = []

    alias_rules: list[tuple[tuple[str, ...], str]] = [
        (("first name", "given name"), "first_name"),
        (("last name", "family name", "surname"), "last_name"),
        (("full name", "your name", "candidate name"), "full_name"),
        (("email", "e mail"), "email"),
        (("phone", "mobile", "telephone", "contact number"), "phone"),
        (("city", "location", "address"), "location"),
        (("linkedin",), "linkedin_url"),
        (("github",), "github_url"),
        (("portfolio", "website", "personal site"), "portfolio_url"),
        (("employment history", "previous company", "employer"), "employment_history"),
        (("current role", "current title", "headline"), "headline"),
        (("notice period", "availability"), "notice_period"),
        (("salary", "compensation", "expected ctc"), "expected_salary"),
        (("years of experience", "total experience", "work experience"), "work_experience_years"),
        (("education", "degree", "university", "college"), "education_highest"),
        (("skills",), "skills"),
    ]

    for raw_label in unfamiliar_labels:
        norm = _normalize_label(raw_label)
        if not norm:
            continue
        if SENSITIVE_LABEL_RE.search(raw_label):
            # Strict rule: never heuristically remap sensitive legal/work-authorization labels.
            if "visa" in norm and "visa_sponsorship" in fields:
                resolved[raw_label] = "visa_sponsorship"
            elif ("authorized" in norm or "work authorization" in norm) and "work_authorization" in fields:
                resolved[raw_label] = "work_authorization"
            continue
        matched = ""
        for phrases, target_key in alias_rules:
            if target_key in fields and fields[target_key].get("value") and any(p in norm for p in phrases):
                matched = target_key
                break
        if matched:
            resolved[raw_label] = matched
        else:
            remaining.append(raw_label)

    if use_ai and remaining and allowed_keys:
        import json

        safe_labels = [lbl[:120] for lbl in remaining[:12] if not SENSITIVE_LABEL_RE.search(lbl)]
        if safe_labels:
            ai_inputs = {
                "allowed_keys_json": json.dumps(
                    [
                        {"key": k, "label": (fields[k]["field_label"] if k in fields else k)}
                        for k in allowed_keys
                        if not (k in fields and fields[k].get("is_sensitive"))
                    ]
                ),
                "labels_json": json.dumps(safe_labels),
            }
            try:
                assert_safe_inputs(ai_inputs)
                res = AIService().execute(
                    prompt_name="form_field_interpretation",
                    version="v1",
                    inputs=ai_inputs,
                    user=user,
                )
                for item in (res.data or {}).get("mappings") or []:
                    if not isinstance(item, dict):
                        continue
                    lbl = str(item.get("label") or "")
                    key = str(item.get("matched_key") or "")
                    conf = str(item.get("confidence") or "").lower()
                    if (
                        lbl in safe_labels
                        and key in fields
                        and not fields[key].get("is_sensitive")
                        and conf in {"high", "medium"}
                    ):
                        resolved[lbl] = key
            except AIServiceError:
                pass

    return resolved
