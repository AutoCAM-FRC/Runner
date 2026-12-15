import json


_COMPLETION_MESSAGES = (
    "Invalid job artifact type",
    "Unable to parse JSON",
    "Job ID and claim token headers are required. Update the runner.",
)
_COMPLETION_FIELDS = {
    "file", "data", "arrangement", "mode", "version", "inputs", "assignments",
    "stock", "files", "fingerprint", "placements", "geometry", "spacing",
    "frame", "proposed", "error", "excess_parts", "oversized_parts",
    "total_machining_time", "review_required", "program_count",
}


def _completion_rejection(response):
    try:
        body = response.json()
    except ValueError:
        return None
    if isinstance(body, dict):
        message = body.get("message")
        return message if message in _COMPLETION_MESSAGES else None
    if not isinstance(body, list):
        return None

    # Zod wraps the success and error variants in a union. Report only known
    # field names, since validation messages and keys can contain submitted data.
    fields = {}
    pending = list(reversed(body))
    while pending and len(fields) < 6:
        issue = pending.pop()
        if not isinstance(issue, dict):
            continue
        path = issue.get("path")
        if isinstance(path, list) and path:
            field = []
            for name in path:
                if not isinstance(name, str) or name not in _COMPLETION_FIELDS:
                    break
                field.append(name)
            if field and (len(field) > 1 or len(path) == 1):
                fields[".".join(field)] = None
        branches = issue.get("errors")
        if isinstance(branches, list):
            for branch in reversed(branches):
                if isinstance(branch, list):
                    pending.extend(reversed(branch))
    if fields:
        return f"Invalid completion fields ({', '.join(fields)})"
    return None


def send_job_error(session, error_message):
    message = str(error_message).strip() or "Unknown job failure"
    response = session.post(
        session.base_url + "/api/jobs/complete",
        files={
            "data": (
                None,
                json.dumps({"error": message[:2000], "excess_parts": []}),
                "application/json",
            )
        },
        timeout=30,
    )
    response.raise_for_status()


def ensure_completion_response(session, response, context):
    if response is None:
        raise RuntimeError(context + ": no completion response")
    if response.status_code == 422:
        detail = _completion_rejection(response)
        if detail:
            raise RuntimeError(f"{context} rejected (HTTP 422). {detail}")
    response.raise_for_status()
