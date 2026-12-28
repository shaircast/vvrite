"""The recognition models offered in Settings and the setup wizard."""

from vvrite import tinyasr
from vvrite.model_adapter import MODEL_ID as QWEN_MODEL_ID


def model_choices(current_id: str, asr_language: str) -> list[tuple[str, str, str | None]]:
    """(model_id, title, locale key of its description), always with the current one.

    TinyASR's size depends on the recognition language: "auto" needs all of them.
    """
    choices = [(QWEN_MODEL_ID, "Qwen3-ASR 1.7B (2.3 GB)", "settings.model.qwen_hint")]
    if tinyasr.is_available() or current_id == tinyasr.MODEL_ID:
        size = 300 if asr_language == "auto" else 40
        choices.append((tinyasr.MODEL_ID, f"TinyASR ({size} MB)", "settings.model.tinyasr_hint"))
    if current_id not in {model_id for model_id, _, _ in choices}:
        choices.append((current_id, current_id, None))
    return choices
