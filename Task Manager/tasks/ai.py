import calendar
import re
from datetime import date, timedelta
from typing import Any

from django.conf import settings
from django.utils import timezone

from .models import Task


class LLMUnavailableError(Exception):
    """Raised when LLM parsing mode is requested/enabled without a valid LLM_API_KEY."""


class AIParserError(Exception):
    """Raised when the natural-language parser or task breakdown fails."""


_RECURRENCE_PATTERNS: list[tuple[re.Pattern[str], str]] = [
    (re.compile(r"\b(?:of\s+)?every\s+day\b|\bdaily\b", re.IGNORECASE), "daily"),
    (re.compile(r"\b(?:of\s+)?every\s+week\b|\bweekly\b", re.IGNORECASE), "weekly"),
    (re.compile(r"\b(?:of\s+)?every\s+month\b|\bmonthly\b", re.IGNORECASE), "monthly"),
    (re.compile(r"\b(?:of\s+)?every\s+year\b|\byearly\b|\bannually\b", re.IGNORECASE), "yearly"),
]

_PRIORITY_PATTERNS: list[tuple[re.Pattern[str], str]] = [
    (
        re.compile(
            r"\b(?:urgent|asap|critical|immediately|high\s+priority)\b:?",
            re.IGNORECASE,
        ),
        Task.PRIORITY_HIGH,
    ),
    (
        re.compile(r"\b(?:low\s+priority|someday|whenever)\b:?", re.IGNORECASE),
        Task.PRIORITY_LOW,
    ),
]

_ISO_DATE_RE = re.compile(r"\b(?:on|by|due)?\s*(\d{4}-\d{2}-\d{2})\b", re.IGNORECASE)
_IN_DAYS_RE = re.compile(r"\bin\s+(\d+)\s+days?\b", re.IGNORECASE)
_ORDINAL_DAY_RE = re.compile(
    r"\b(?:on\s+)?(?:the\s+)?(\d{1,2})(?:st|nd|rd|th)(?:\s+of)?\b",
    re.IGNORECASE,
)
_TOMORROW_RE = re.compile(r"\btomorrow\b", re.IGNORECASE)
_TODAY_RE = re.compile(r"\btoday\b", re.IGNORECASE)
_NEXT_WEEK_RE = re.compile(r"\bnext\s+week\b", re.IGNORECASE)

_LEADING_FILLER_RE = re.compile(
    r"^(?:please\s+)?(?:remind\s+me\s+to|don'?t\s+forget\s+to|i\s+need\s+to|need\s+to|todo\s*:|task\s*:)\s+",
    re.IGNORECASE,
)
_TRAILING_PREPOSITION_RE = re.compile(r"(?:\s+\b(?:on|by|at|for|in|of|the)\b)+\s*$", re.IGNORECASE)
_CONJUNCTION_SPLIT_RE = re.compile(r"\s*(?:,|;|\band\b)\s*", re.IGNORECASE)


def _next_occurrence_of_day(base_date: date, day: int) -> date | None:
    """Return the next calendar date >= base_date whose day-of-month equals `day`."""
    if day < 1 or day > 31:
        return None
    year = base_date.year
    month = base_date.month
    start_offset = 0 if base_date.day <= day else 1
    for offset in range(start_offset, start_offset + 13):
        total_months = (year * 12 + (month - 1)) + offset
        cand_year, cand_month_zero = divmod(total_months, 12)
        cand_month = cand_month_zero + 1
        max_day = calendar.monthrange(cand_year, cand_month)[1]
        if day <= max_day:
            return date(cand_year, cand_month, day)
    return None


def _clean_title(raw_text: str, spans_to_strip: list[re.Pattern[str]]) -> str:
    """Remove matched temporal/recurrence/filler fragments to form a concise title."""
    cleaned = raw_text.strip()
    while True:
        updated = _LEADING_FILLER_RE.sub("", cleaned).strip()
        if updated == cleaned:
            break
        cleaned = updated

    for pattern in spans_to_strip:
        cleaned = pattern.sub(" ", cleaned)

    cleaned = re.sub(r"\s+", " ", cleaned).strip(" ,;:-")
    cleaned = _TRAILING_PREPOSITION_RE.sub("", cleaned).strip(" ,;:-")
    if not cleaned:
        cleaned = raw_text.strip()

    cleaned = cleaned[:255].strip()
    if cleaned and cleaned[0].islower():
        cleaned = cleaned[0].upper() + cleaned[1:]
    return cleaned


def _parse_with_llm(text: str, base_date: date, api_key: str) -> dict[str, Any]:
    """
    Swappable LLM adapter hook.

    In v1, rule-based parsing handles natural-language inputs offline. When a production
    LLM client is plugged in here, it will receive `text`, `base_date`, and `api_key`
    and return the exact same dictionary contract.
    """
    raise AIParserError(
        "LLM provider integration is not implemented in this offline build; set USE_LLM=False."
    )


def _parse_rule_based(text: str, base_date: date) -> dict[str, Any]:
    """Parse natural-language task text into structured task fields using deterministic rules."""
    cleaned_text = text.strip()
    due_date_value: date | None = None
    recurrence: str | None = None
    priority: str = Task.PRIORITY_MEDIUM
    patterns_to_strip: list[re.Pattern[str]] = []

    # 1. Recurrence detection
    for pattern, cadence in _RECURRENCE_PATTERNS:
        if pattern.search(cleaned_text):
            recurrence = cadence
            patterns_to_strip.append(pattern)
            break

    # 2. Priority detection
    for pattern, prio in _PRIORITY_PATTERNS:
        if pattern.search(cleaned_text):
            priority = prio
            patterns_to_strip.append(pattern)
            break

    # 3. Date detection (explicit ISO date -> relative keywords -> ordinal day of month)
    iso_match = _ISO_DATE_RE.search(cleaned_text)
    if iso_match:
        try:
            due_date_value = date.fromisoformat(iso_match.group(1))
            patterns_to_strip.append(_ISO_DATE_RE)
        except ValueError:
            due_date_value = None

    if due_date_value is None and _TOMORROW_RE.search(cleaned_text):
        due_date_value = base_date + timedelta(days=1)
        patterns_to_strip.append(_TOMORROW_RE)
    elif due_date_value is None and _TODAY_RE.search(cleaned_text):
        due_date_value = base_date
        patterns_to_strip.append(_TODAY_RE)
    elif due_date_value is None and _NEXT_WEEK_RE.search(cleaned_text):
        due_date_value = base_date + timedelta(days=7)
        patterns_to_strip.append(_NEXT_WEEK_RE)
    elif due_date_value is None:
        in_days_match = _IN_DAYS_RE.search(cleaned_text)
        if in_days_match:
            days = int(in_days_match.group(1))
            due_date_value = base_date + timedelta(days=days)
            patterns_to_strip.append(_IN_DAYS_RE)

    if due_date_value is None:
        ordinal_match = _ORDINAL_DAY_RE.search(cleaned_text)
        if ordinal_match:
            day_num = int(ordinal_match.group(1))
            resolved = _next_occurrence_of_day(base_date, day_num)
            if resolved is not None:
                due_date_value = resolved
                patterns_to_strip.append(_ORDINAL_DAY_RE)

    title = _clean_title(cleaned_text, patterns_to_strip)

    return {
        "title": title,
        "description": cleaned_text,
        "due_date": due_date_value.isoformat() if due_date_value else None,
        "recurrence": recurrence,
        "priority": priority,
    }


def parse_task_text(
    text: str,
    today: date | None = None,
    *,
    use_llm: bool = False,
) -> dict[str, Any]:
    """
    Parse a natural-language task request into structured Task fields.

    Signature & Contract:
        parse_task_text(text: str, today: date | None = None, *, use_llm: bool = False) -> dict

    Returns:
        {
            "title": str,
            "description": str,
            "due_date": str | None,      # YYYY-MM-DD or None
            "recurrence": str | None,    # e.g. "daily", "weekly", "monthly", "yearly", or None
            "priority": str,             # "low", "medium", or "high"
        }
    """
    if not isinstance(text, str) or not text.strip():
        raise AIParserError("Task text must be a non-empty string.")

    base_date = today or timezone.localdate()
    llm_enabled = bool(use_llm or getattr(settings, "USE_LLM", False))
    if llm_enabled:
        api_key = getattr(settings, "LLM_API_KEY", None)
        if not api_key or not str(api_key).strip():
            raise LLMUnavailableError(
                "LLM mode is configured or requested, but LLM_API_KEY is missing or empty."
            )
        return _parse_with_llm(text, base_date, str(api_key).strip())

    return _parse_rule_based(text, base_date)


def _format_segment_title(segment: str) -> str:
    """Normalize a subtask title segment and enforce the 255-char model limit."""
    cleaned = re.sub(r"\s+", " ", segment).strip(" .,:;-")[:255].strip()
    if cleaned and cleaned[0].islower():
        cleaned = cleaned[0].upper() + cleaned[1:]
    return cleaned


def break_down_task(task: Task) -> list[dict[str, Any]]:
    """
    Break a parent Task into a list of structured subtask dictionaries.

    Splits on conjunctions/commas ('and', ',', ';') when present; otherwise generates
    three structured execution phases (Plan, Execute, Review).
    """
    due_date_str = task.due_date.isoformat() if task.due_date else None
    raw_parts = [
        _format_segment_title(part)
        for part in _CONJUNCTION_SPLIT_RE.split(task.title)
        if part and part.strip(" .,:;-")
    ]

    if len(raw_parts) < 2 and task.description and task.description.strip() != task.title.strip():
        desc_parts = [
            _format_segment_title(part)
            for part in _CONJUNCTION_SPLIT_RE.split(task.description)
            if part and part.strip(" .,:;-")
        ]
        if len(desc_parts) >= 2:
            raw_parts = desc_parts

    if len(raw_parts) >= 2:
        return [
            {
                "title": part,
                "description": f"Subtask of '{task.title}': {part}",
                "due_date": due_date_str,
                "priority": task.priority,
                "completed": False,
            }
            for part in raw_parts
        ]

    base_title = task.title.strip()
    templates = [
        ("Plan", f"Plan requirements and scope for: {base_title}"),
        ("Execute", f"Complete core work for: {base_title}"),
        ("Review", f"Verify and finalize: {base_title}"),
    ]
    return [
        {
            "title": f"{prefix}: {base_title}"[:255],
            "description": desc,
            "due_date": due_date_str,
            "priority": task.priority,
            "completed": False,
        }
        for prefix, desc in templates
    ]
