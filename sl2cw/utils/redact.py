"""Redaction utilities for share-safe exports."""

import re
from typing import Any


# Patterns to redact
_ACCOUNT_ID_RE = re.compile(r"\b\d{12}\b")
_ARN_RE = re.compile(r"arn:aws[a-z-]*:[^:]+:[^:]*:\d{12}:[^\s\"',}]+")
_KMS_KEY_RE = re.compile(r"arn:aws[a-z-]*:kms:[^:]+:\d{12}:key/[a-f0-9-]+")


def redact_value(value: str) -> str:
    """Redact sensitive patterns in a string value."""
    value = _KMS_KEY_RE.sub("arn:aws:kms:***:***:key/***", value)
    value = _ARN_RE.sub("arn:aws:***:***:***:***", value)
    value = _ACCOUNT_ID_RE.sub("***REDACTED***", value)
    return value


def redact_dict(data: Any) -> Any:
    """Recursively redact sensitive values in a dict/list structure."""
    if isinstance(data, dict):
        return {k: redact_dict(v) for k, v in data.items()}
    elif isinstance(data, list):
        return [redact_dict(item) for item in data]
    elif isinstance(data, str):
        return redact_value(data)
    return data
