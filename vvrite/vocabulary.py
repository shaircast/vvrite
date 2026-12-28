"""Small, explicitly selected project vocabularies for ASR spelling hints.

These are recognition hints, not text-replacement rules. No project detection,
filesystem scanning, or correction learning happens here. Keep the unscoped
prompt identical to the existing custom-words path for controlled comparisons.
"""

from __future__ import annotations

from collections.abc import Mapping
import re
import unicodedata


MAX_PROFILES = 20
MAX_PROJECT_WORDS = 50
MAX_PROJECT_CHARS = 1000
MAX_PROFILE_NAME_CHARS = 60


def parse_terms(text: str) -> tuple[str, ...]:
    """Validate comma/newline-separated spellings, preserving case and symbols.

    Limits apply after normalization and exact deduplication. They bound the
    extra project context, not the pre-existing global custom-words preference.
    Empty vocabularies are valid. Invalid/oversized input must be shown to the
    caller rather than silently truncating words or identifiers.
    """
    if not isinstance(text, str):
        raise ValueError("Project words must be text")
    text = unicodedata.normalize("NFC", text)
    if any(unicodedata.category(char) in {"Cc", "Cs"} and char not in "\r\n\t"
           for char in text):
        raise ValueError("Project words contain invalid characters")
    terms = tuple(dict.fromkeys(part.strip() for part in re.split(r"[,\r\n]", text)
                               if part.strip()))
    if len(terms) > MAX_PROJECT_WORDS:
        raise ValueError(f"A project may contain at most {MAX_PROJECT_WORDS} spellings")
    if len(", ".join(terms)) > MAX_PROJECT_CHARS:
        raise ValueError(f"Project spellings may contain at most {MAX_PROJECT_CHARS} characters")
    return terms


def normalize_project_words(text: str) -> str:
    return ", ".join(parse_terms(text))


def normalize_profiles(value) -> list[dict[str, str]]:
    """Return detached valid profiles from a stored JSON value.

    Recover usable entries if preferences are malformed. Skip invalid profiles
    and duplicate IDs; never activate another project to replace a missing ID.
    UI callers validate edits before saving to avoid lossy recovery on writes.
    """
    if not isinstance(value, (list, tuple)):
        return []
    profiles = []
    seen = set()
    for item in value:
        if not isinstance(item, Mapping):
            continue
        profile_id, name, words = (item.get(key) for key in ("id", "name", "words"))
        if not isinstance(profile_id, str) or not profile_id.strip() or len(profile_id) > 64:
            continue
        if profile_id in seen or not isinstance(name, str):
            continue
        name = unicodedata.normalize("NFC", name.strip())
        if not name or len(name) > MAX_PROFILE_NAME_CHARS:
            continue
        if any(unicodedata.category(char).startswith("C") for char in name + profile_id):
            continue
        try:
            words = normalize_project_words(words)
        except ValueError:
            continue
        profiles.append({"id": profile_id, "name": name, "words": words})
        seen.add(profile_id)
        if len(profiles) == MAX_PROFILES:
            break
    return profiles


def selected_project_words(profiles, active_id: str) -> str:
    """Resolve only the explicitly selected profile; a stale ID selects none."""
    if not isinstance(active_id, str) or not active_id:
        return ""
    return next((profile["words"] for profile in normalize_profiles(profiles)
                 if profile["id"] == active_id), "")


def project_words_for_preferences(prefs) -> str:
    """Use a session's frozen spelling hints, or resolve saved preferences."""
    frozen = getattr(prefs, "project_words", None)
    if isinstance(frozen, str):
        return normalize_project_words(frozen)
    # A recording starts on a hotkey worker while Settings saves on the main
    # thread. A newly selected ID may appear after the first profile-list read.
    # Retry that mismatch once, without ever substituting another project or
    # waiting indefinitely for concurrent edits to settle.
    for _ in range(2):
        profiles = normalize_profiles(getattr(prefs, "project_vocabularies", []))
        active_id = getattr(prefs, "active_vocabulary_id", "")
        if not isinstance(active_id, str) or not active_id:
            return ""
        profile = next((item for item in profiles if item["id"] == active_id), None)
        if profile is not None:
            return profile["words"]
    return ""


def build_system_prompt(global_words: str, project_words: str = "") -> str | None:
    """Build the same spelling prompt with bounded project context first.

    Selecting a profile changes only the candidate spellings. It does not force
    Korean, translate technical terms, or rewrite a transcript after inference.
    Existing global text is retained verbatim (apart from legacy outer trim).
    """
    words = spelling_hints(global_words, project_words)
    return f"Use the following spellings: {words}" if words else None


def spelling_hints(global_words: str, project_words: str = "") -> str:
    """Comma-separated spellings, with the selected project's words first."""
    parts = (normalize_project_words(project_words), global_words.strip())
    return ", ".join(part for part in parts if part)
