import json


def failure_message(error, limit=2000):
    """The text AutoCAM shows for a failed job, with where its Fusion file was kept."""
    message = str(error).strip() or "Unknown job failure"
    saved_to = getattr(error, "saved_to", None)
    if not saved_to:
        return message[:limit]
    # AutoCAM shows this on one line, so the note must read as its own sentence.
    note = f"\n\nThe Fusion file is saved as {saved_to}."
    message = message[: max(0, limit - len(note) - 1)]
    if not message.endswith((".", "!", "?")):
        message += "."
    return message + note


def send_job_error(session, error_message):
    """Report a failed job; pass the exception itself so its saved file is named."""
    message = failure_message(error_message)
    response = session.post(
        session.base_url + "/api/jobs/complete",
        files={
            "data": (
                None,
                json.dumps({"error": message, "excess_parts": []}),
                "application/json",
            )
        },
        timeout=30,
    )
    response.raise_for_status()


def ensure_completion_response(session, response, context):
    if response is None:
        raise RuntimeError(context + ": no completion response")
    response.raise_for_status()
