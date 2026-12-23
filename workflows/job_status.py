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


def post_completion(session, make_files, timeout, context):
    """POST a job's result to the server it came from, falling back to the others.

    Websites on one database hand out each other's jobs. An older one rejects a
    result it doesn't know yet (a true-shape arrangement) as unprocessable, so
    on a 422 the same result goes to each other server this runner polls. Only
    a server holding this very claim (same database, key and claim token) can
    accept it; anywhere else it is refused and nothing changes.
    """
    response = session.post(
        session.base_url + "/api/jobs/complete", files=make_files(), timeout=timeout
    )
    if response.status_code != 422:
        return response
    for other in getattr(session, "fallbacks", ()):
        try:
            retry = other.post(
                other.base_url + "/api/jobs/complete", files=make_files(), timeout=timeout
            )
        except Exception:
            continue
        if 200 <= retry.status_code < 300:
            log = getattr(session, "log", None)
            if log:
                log(f"{context}: {session.server_name} refused the result; {other.server_name} took it")
            return retry
    return response
