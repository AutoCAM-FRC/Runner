import json
from types import SimpleNamespace
from unittest.mock import Mock

import pytest

from workflows.job_status import ensure_completion_response, send_job_error


@pytest.mark.parametrize(
    "body, detail",
    [
        ({"message": "Invalid job artifact type"}, "Invalid job artifact type"),
        (
            [{"code": "invalid_union", "path": [], "errors": [
                [{"code": "invalid_union", "path": ["data", "arrangement", "mode"],
                  "message": "private validation detail"}],
                [{"code": "invalid_type", "path": ["data", "error"]}],
            ]}],
            "Invalid completion fields (data.arrangement.mode, data.error)",
        ),
    ],
)
def test_rejected_completion_reports_safe_detail(body, detail):
    rejected = Mock(status_code=422)
    rejected.json.return_value = body
    rejected.raise_for_status.side_effect = RuntimeError("generic HTTP 422")
    session = Mock(base_url="https://example.invalid")
    session.post.return_value = Mock()

    with pytest.raises(RuntimeError) as failure:
        ensure_completion_response(session, rejected, "Arrange completion")

    send_job_error(session, str(failure.value))
    fields = session.post.call_args.kwargs["files"]
    assert json.loads(fields["data"][1]) == {
        "error": f"Arrange completion rejected (HTTP 422). {detail}",
        "excess_parts": [],
    }


@pytest.mark.parametrize(
    "body",
    [
        {"message": "private response text"},
        [{"path": ["data", "private response text"], "message": "private response text"}],
        ValueError("private invalid JSON"),
    ],
)
def test_unknown_422_details_are_not_copied(body):
    response = Mock(status_code=422)
    if isinstance(body, ValueError):
        response.json.side_effect = body
    else:
        response.json.return_value = body
    response.raise_for_status.side_effect = RuntimeError("generic HTTP 422")

    with pytest.raises(RuntimeError, match="^generic HTTP 422$"):
        ensure_completion_response(None, response, "Arrange completion")


def test_successful_completion_does_not_read_response_body():
    response = SimpleNamespace(status_code=204, raise_for_status=Mock())
    ensure_completion_response(None, response, "Arrange completion")
    response.raise_for_status.assert_called_once_with()
