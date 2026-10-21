import json
from ..config import BASE_URL


def send_job_error(session, error_message):
    message = str(error_message).strip() or "Unknown job failure"
    response = session.post(
        BASE_URL + "/api/jobs/complete",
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
    response.raise_for_status()
