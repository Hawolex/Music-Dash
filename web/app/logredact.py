"""Keep login secrets out of the access log.

uvicorn logs every request line with its query string. Subsonic apps send their
login there (p = password, t + s = token and salt, apiKey), and the token and
salt can be sent again by anyone who reads the log. The OpenID Connect callback
carries a one-time code and the state. This filter replaces those values with
"***" before the line is written; the rest of the line stays as it was.
"""

import logging
import re

# (path prefix, query fields whose values are hidden on that path)
RULES = (
    ("/rest/", ("p", "t", "s", "apiKey")),
    ("/api/auth/oidc/callback", ("code", "state")),
)
_PATTERNS = tuple(
    (prefix, re.compile(r"([?&](?:%s)=)[^&\s]*" % "|".join(map(re.escape, fields))))
    for prefix, fields in RULES)


def redact(path: str) -> str:
    """The request path with the secret query values replaced by ***."""
    if "?" not in path:
        return path
    for prefix, pattern in _PATTERNS:
        if path.startswith(prefix):
            return pattern.sub(r"\1***", path)
    return path


class RedactSecrets(logging.Filter):
    """Filter for uvicorn.access: its args are (client, method, path, http version, status)."""

    def filter(self, record: logging.LogRecord) -> bool:
        """Hide the secrets in the path argument; never drops a line."""
        args = record.args
        if isinstance(args, tuple) and len(args) >= 3 and isinstance(args[2], str):
            record.args = args[:2] + (redact(args[2]),) + args[3:]
        return True


def install() -> None:
    """Add the filter to uvicorn's access logger (once per process)."""
    logger = logging.getLogger("uvicorn.access")
    if not any(isinstance(f, RedactSecrets) for f in logger.filters):
        logger.addFilter(RedactSecrets())
