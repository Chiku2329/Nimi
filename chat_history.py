"""Bounded chat history helpers.

Uploaded document contents are sent only with the current request. History keeps
the user's instruction and attachment names, never the extracted document body.
"""

MAX_HISTORY = 8
MAX_HISTORY_CHARS = 12_000
MAX_HISTORY_MESSAGE_CHARS = 4_000


def trim_history(
    history,
    max_messages: int = MAX_HISTORY,
    max_chars: int = MAX_HISTORY_CHARS,
    max_message_chars: int = MAX_HISTORY_MESSAGE_CHARS,
):
    """Keep recent turn context within hard per-message and aggregate budgets."""
    recent = []
    for item in list(history or [])[-max_messages:]:
        if not isinstance(item, dict) or item.get("role") not in {"user", "assistant"}:
            continue
        content = item.get("content", "")
        if not isinstance(content, str):
            content = str(content)
        if len(content) > max_message_chars:
            marker = "\n[Earlier content truncated from chat history.]"
            content = content[: max(0, max_message_chars - len(marker))] + marker
        recent.append({"role": item["role"], "content": content})

    # A resumed conversation should begin with a user turn, not an orphan reply.
    if recent and recent[0]["role"] == "assistant":
        recent.pop(0)

    while sum(len(item["content"]) for item in recent) > max_chars and recent:
        recent.pop(0)
        if recent and recent[0]["role"] == "assistant":
            recent.pop(0)
    return recent


def history_user_entry(user_text: str, attachment_names=None) -> dict[str, str]:
    """Keep the user's request and attachment labels, never extracted file text."""
    content = user_text if isinstance(user_text, str) else ""
    names = [str(name)[:200] for name in (attachment_names or []) if str(name).strip()]
    if names:
        content += "\n[Attached files: " + ", ".join(names) + "]"
    return {"role": "user", "content": content}


def prompt_size_breakdown(messages) -> dict[str, int]:
    """Count prompt sections without logging any prompt contents."""
    items = list(messages or [])
    system_chars = sum(
        len(item.get("content", "")) for item in items
        if isinstance(item, dict) and item.get("role") == "system"
        and isinstance(item.get("content", ""), str)
    )
    history_chars = sum(
        len(item.get("content", "")) for item in items[1:-1]
        if isinstance(item, dict) and isinstance(item.get("content", ""), str)
    )
    user_text_chars = 0
    image_payload_chars = 0
    if items:
        current = items[-1].get("content", "") if isinstance(items[-1], dict) else ""
        if isinstance(current, str):
            user_text_chars = len(current)
        elif isinstance(current, list):
            for part in current:
                if not isinstance(part, dict):
                    continue
                text_value = part.get("text")
                if isinstance(text_value, str):
                    user_text_chars += len(text_value)
                image = part.get("image_url")
                if isinstance(image, dict) and isinstance(image.get("url"), str):
                    image_payload_chars += len(image["url"])
    return {
        "system_chars": system_chars,
        "history_chars": history_chars,
        "user_text_chars": user_text_chars,
        "image_payload_chars": image_payload_chars,
    }
