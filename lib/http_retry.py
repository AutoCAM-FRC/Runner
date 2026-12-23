"""HTTP sessions that ride out a server restart.

AutoCAM restarts when it deploys. A request caught mid-restart fails with a
dropped connection ("Connection aborted.", ConnectionResetError 10054) or a
502/503/504 from the proxy, and without a retry that one blip was reported as
the job's result: a good layout shown as "Refused". These sessions retry such
failures with backoff for about a minute and a half, long enough for a deploy.

POSTs are retried too: AutoCAM takes a repeated job completion from the same
claim as already done, and a repeated job request returns the same job.
Bodies are bytes by then (requests reads `files=` into memory), so a retry
sends the whole upload again.
"""

import requests
from requests.adapters import HTTPAdapter
from urllib3.util.retry import Retry

# Waits of 2, 4, 8, 16, 30 and 30 s between the 7 tries: about 90 s in all.
ATTEMPTS = 6
BACKOFF = 2
BACKOFF_MAX = 30
RETRY_STATUSES = (502, 503, 504)


def _retry() -> Retry:
    options = dict(
        total=ATTEMPTS,
        connect=ATTEMPTS,
        read=ATTEMPTS,
        status=ATTEMPTS,
        backoff_factor=BACKOFF,
        status_forcelist=RETRY_STATUSES,
        raise_on_status=False,
        respect_retry_after_header=True,
    )
    # Whichever urllib3 Fusion's Python has: 2.x, 1.26, or older (method_whitelist).
    for extra in (
        dict(allowed_methods=None, backoff_max=BACKOFF_MAX),
        dict(allowed_methods=False),
        dict(method_whitelist=False),
    ):
        try:
            retry = Retry(**options, **extra)
        except TypeError:
            continue
        if "backoff_max" not in extra:
            # Older urllib3 caps the wait with a class attribute instead; naming
            # the old one when the new exists only earns a deprecation warning.
            name = "DEFAULT_BACKOFF_MAX" if "DEFAULT_BACKOFF_MAX" in dir(Retry) else "BACKOFF_MAX"
            setattr(retry, name, BACKOFF_MAX)
        return retry
    return Retry(total=ATTEMPTS, backoff_factor=BACKOFF)


def retrying(session: requests.Session) -> requests.Session:
    """Make `session` retry dropped connections and gateway errors."""
    adapter = HTTPAdapter(max_retries=_retry())
    session.mount("https://", adapter)
    session.mount("http://", adapter)
    return session


def new_session() -> requests.Session:
    return retrying(requests.Session())
