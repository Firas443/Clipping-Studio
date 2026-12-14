"""Central logging configuration for the application."""

from __future__ import annotations

import logging
import re


_SECRET_PATTERNS = (
    re.compile(r"(?i)\b(Bearer|OAuth)\s+[A-Za-z0-9._~+\-/=]+"),
    re.compile(
        r"(?i)\b(access_token|refresh_token|client_secret|id_token|authorization_code)"
        r"(['\"]?\s*[:=]\s*['\"]?)([^'\"\s,}&]+)"
    ),
)


def redact_secrets(message: str) -> str:
    """Remove common OAuth credentials before a message reaches any log handler."""

    redacted = _SECRET_PATTERNS[0].sub(lambda match: f"{match.group(1)} <redacted>", message)
    return _SECRET_PATTERNS[1].sub(
        lambda match: f"{match.group(1)}{match.group(2)}<redacted>", redacted
    )


class SecretRedactionFilter(logging.Filter):
    def filter(self, record: logging.LogRecord) -> bool:
        record.msg = redact_secrets(record.getMessage())
        record.args = ()
        return True


def configure_logging(level: str = "INFO") -> None:
    """Configure concise, structured key/value-friendly console logging."""

    numeric_level = getattr(logging, level.upper(), logging.INFO)
    logging.basicConfig(
        level=numeric_level,
        format="%(asctime)s level=%(levelname)s logger=%(name)s message=%(message)s",
        datefmt="%Y-%m-%dT%H:%M:%S",
        force=True,
    )
    root = logging.getLogger()
    for handler in root.handlers:
        handler.addFilter(SecretRedactionFilter())
    # INFO-level HTTP client logs include complete request URLs. Some platform APIs
    # use query-string tokens, so keep these libraries quiet unless diagnosing locally.
    logging.getLogger("httpx").setLevel(logging.WARNING)
    logging.getLogger("httpcore").setLevel(logging.WARNING)
