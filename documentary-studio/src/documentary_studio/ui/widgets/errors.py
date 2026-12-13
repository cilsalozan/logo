from pydantic import ValidationError

FIELD_LABELS = {
    "title": "Title",
    "topic": "Topic",
    "target_duration_min": "Target duration",
    "language": "Language",
    "style": "Style",
    "audience": "Target audience",
    "instructions": "Instructions",
}


def format_validation_error(err: ValidationError) -> str:
    lines = []
    for e in err.errors():
        field = FIELD_LABELS.get(str(e["loc"][0]) if e["loc"] else "", "Input")
        msg = e["msg"].removeprefix("Value error, ")
        if e["type"] == "string_too_short":
            msg = "is required"
        lines.append(f"• {field}: {msg}")
    return "\n".join(lines)
