"""Sanitization helpers for IaC template generation.

All user-controlled values (source names, subscriber names, descriptions,
regions, account IDs, log group patterns) MUST be sanitized before interpolation
into generated IaC templates to prevent injection attacks.
"""

from __future__ import annotations

import re


def _strip_control_chars(value: str) -> str:
    """Remove control characters and null bytes."""
    return re.sub(r'[\x00-\x08\x0b\x0c\x0e-\x1f\x7f]', '', value)


def yaml_safe(value: str) -> str:
    """Sanitize a value for safe interpolation into YAML.

    Removes/escapes characters that could break YAML structure:
    - Newlines (could inject new YAML keys)
    - Colons followed by space (YAML key separator)
    - Hash/pound (YAML comments)
    - Curly braces (YAML flow mappings)
    - Square brackets (YAML flow sequences)
    """
    value = _strip_control_chars(value)
    # Replace newlines with spaces
    value = value.replace('\n', ' ').replace('\r', ' ')
    # If value contains YAML-special characters, quote it
    if re.search(r'[:#\{\}\[\]|>!&*?]', value):
        # Escape single quotes by doubling them, then wrap in single quotes
        value = value.replace("'", "''")
        return f"'{value}'"
    return value


def hcl_safe(value: str) -> str:
    """Sanitize a value for safe interpolation into HCL (Terraform).

    Escapes characters that could break HCL string literals:
    - Backslashes
    - Double quotes
    - Dollar-brace (HCL interpolation)
    - Percent-brace (HCL template directives, e.g. %{if}, %{for})
    - Newlines
    """
    value = _strip_control_chars(value)
    value = value.replace('\\', '\\\\')
    value = value.replace('"', '\\"')
    value = value.replace('${', '$${')  # escape HCL interpolation
    value = value.replace('%{', '%%{')  # escape HCL template directives
    value = value.replace('\n', '\\n').replace('\r', '')
    return value


def ts_safe(value: str) -> str:
    """Sanitize a value for safe interpolation into TypeScript string literals.

    Escapes characters that could break single-quoted TS strings:
    - Backslashes
    - Single quotes
    - Newlines
    - Template literal markers (backticks)
    """
    value = _strip_control_chars(value)
    value = value.replace('\\', '\\\\')
    value = value.replace("'", "\\'")
    value = value.replace('`', '\\`')
    value = value.replace('${', '\\${')  # escape template interpolation
    value = value.replace('\n', '\\n').replace('\r', '')
    return value


def safe_resource_name(value: str) -> str:
    """Sanitize a value for use as a resource/logical ID (alphanumeric + hyphens only)."""
    return re.sub(r'[^a-zA-Z0-9\-]', '', value)


def one_line(value: str) -> str:
    """Collapse a value to a single line of text for use in comments and descriptions.

    Newlines and other control characters are replaced with spaces, and comment
    terminators are neutralized so a value cannot end a block comment early.
    """
    value = _strip_control_chars(str(value))
    value = " ".join(value.split())
    return value.replace("*/", "* /")


def unique_id(base: str, used: set[str]) -> str:
    """Return ``base``, or ``base`` with a numeric suffix when it is already in ``used``.

    Identifiers derived from user-visible names drop characters that are not
    allowed in resource names, so two different names can map to the same
    identifier. The first one keeps its plain identifier; later ones get ``_2``,
    ``_3`` and so on. The chosen value is added to ``used``.
    """
    candidate = base
    n = 2
    while candidate in used:
        candidate = f"{base}_{n}"
        n += 1
    used.add(candidate)
    return candidate
