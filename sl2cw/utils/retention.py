"""Retention period rounding algorithm for CloudWatch Logs valid values."""

from __future__ import annotations

from typing import Optional

from sl2cw.planning.models import RetentionMapping

# All valid CloudWatch Logs retention values (days), in ascending order.
CW_RETENTION_VALUES = [
    1, 3, 5, 7, 14, 30, 60, 90, 120, 150, 180,
    365, 400, 545, 731, 1096, 1827, 2192, 2557, 2922, 3288, 3653,
]

_MAX_RETENTION = CW_RETENTION_VALUES[-1]  # 3653


def map_retention(days: Optional[int]) -> RetentionMapping:
    """Map a Security Lake lifecycle expiration value to a valid CW Logs retention period.

    Rules:
    - None  → mapped_days=None (Never Expire)
    - days <= max  → nearest CW value >= days
    - days > max   → 3653 with was_capped=True
    """
    if days is None:
        return RetentionMapping(original_days=None, mapped_days=None)

    if days > _MAX_RETENTION:
        return RetentionMapping(
            original_days=days,
            mapped_days=_MAX_RETENTION,
            was_capped=True,
            warning="Retention capped at 3653 days (CW Logs maximum)",
        )

    # Round up: find the smallest valid value >= days
    for value in CW_RETENTION_VALUES:
        if value >= days:
            return RetentionMapping(original_days=days, mapped_days=value)

    # Unreachable given the cap check above, but satisfy the type checker
    return RetentionMapping(
        original_days=days,
        mapped_days=_MAX_RETENTION,
        was_capped=True,
        warning="Retention capped at 3653 days (CW Logs maximum)",
    )
