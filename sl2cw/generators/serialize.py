"""Small serializers that turn CloudFormation-style property dicts into HCL and TypeScript."""

from __future__ import annotations

import re
from typing import Any

from sl2cw.generators.sanitize import hcl_safe, ts_safe

_SNAKE_OVERRIDES = {
    "VPCFlowLogParameters": "vpc_flow_log_parameters",
}
_CAMEL_OVERRIDES = {
    "VPCFlowLogParameters": "vpcFlowLogParameters",
    # The CDK L1 AdvancedFieldSelector property is named equalTo.
    "Equals": "equalTo",
}


def snake(key: str) -> str:
    if key in _SNAKE_OVERRIDES:
        return _SNAKE_OVERRIDES[key]
    return re.sub(r"(?<!^)(?=[A-Z])", "_", key).lower()


def camel(key: str) -> str:
    if key in _CAMEL_OVERRIDES:
        return _CAMEL_OVERRIDES[key]
    return key[0].lower() + key[1:]


def to_hcl(value: Any, indent: int = 0) -> str:
    pad = "  " * indent
    inner = "  " * (indent + 1)
    if isinstance(value, dict):
        if not value:
            return "{}"
        rows = [f"{inner}{snake(k)} = {to_hcl(v, indent + 1)}" for k, v in value.items()]
        return "{\n" + "\n".join(rows) + f"\n{pad}}}"
    if isinstance(value, list):
        if not value:
            return "[]"
        if all(isinstance(v, (str, int, float, bool)) for v in value):
            return "[" + ", ".join(to_hcl(v) for v in value) + "]"
        rows = [f"{inner}{to_hcl(v, indent + 1)}," for v in value]
        return "[\n" + "\n".join(rows) + f"\n{pad}]"
    if isinstance(value, bool):
        return "true" if value else "false"
    if isinstance(value, (int, float)):
        return str(value)
    return f'"{hcl_safe(str(value))}"'


def to_ts(value: Any, indent: int = 0) -> str:
    pad = "  " * indent
    inner = "  " * (indent + 1)
    if isinstance(value, dict):
        if not value:
            return "{}"
        rows = [f"{inner}{camel(k)}: {to_ts(v, indent + 1)}," for k, v in value.items()]
        return "{\n" + "\n".join(rows) + f"\n{pad}}}"
    if isinstance(value, list):
        if not value:
            return "[]"
        if all(isinstance(v, (str, int, float, bool)) for v in value):
            return "[" + ", ".join(to_ts(v) for v in value) + "]"
        rows = [f"{inner}{to_ts(v, indent + 1)}," for v in value]
        return "[\n" + "\n".join(rows) + f"\n{pad}]"
    if isinstance(value, bool):
        return "true" if value else "false"
    if isinstance(value, (int, float)):
        return str(value)
    return f"'{ts_safe(str(value))}'"
