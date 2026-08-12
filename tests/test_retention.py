"""Unit tests for utils/retention.py — map_retention function."""

import pytest
from hypothesis import given, settings
from hypothesis import strategies as st

from sl2cw.utils.retention import CW_RETENTION_VALUES, map_retention


# Feature: sl2cw, Property 1: Retention Round-Up Correctness
@settings(max_examples=100)
@given(st.integers(min_value=0, max_value=10000) | st.none())
def test_retention_round_up(days):
    """Validates: Requirements 5.1, 5.2, 5.3, 5.4"""
    result = map_retention(days)

    if days is None:
        assert result.mapped_days is None
    elif days > 3653:
        assert result.mapped_days == 3653
        assert result.was_capped is True
    else:
        assert result.mapped_days in CW_RETENTION_VALUES
        assert result.mapped_days >= days


# --- None input ---

def test_none_input_returns_none_mapped_days():
    result = map_retention(None)
    assert result.original_days is None
    assert result.mapped_days is None
    assert result.was_capped is False


# --- Exact matches ---

@pytest.mark.parametrize("days", CW_RETENTION_VALUES)
def test_exact_valid_value_maps_to_itself(days):
    result = map_retention(days)
    assert result.mapped_days == days
    assert result.was_capped is False


# --- Round-up boundary values ---

@pytest.mark.parametrize("days, expected", [
    (1, 1),
    (2, 3),
    (3, 3),
    (4, 5),
    (5, 5),
    (6, 7),
    (7, 7),
    (8, 14),
    (14, 14),
    (15, 30),
    (30, 30),
    (31, 60),
    (3653, 3653),
])
def test_round_up_boundary_values(days, expected):
    result = map_retention(days)
    assert result.mapped_days == expected
    assert result.original_days == days
    assert result.was_capped is False


# --- Capping ---

def test_value_exceeding_max_is_capped():
    result = map_retention(3654)
    assert result.mapped_days == 3653
    assert result.was_capped is True
    assert result.warning is not None


def test_large_value_is_capped():
    result = map_retention(99999)
    assert result.mapped_days == 3653
    assert result.was_capped is True


def test_capped_original_days_preserved():
    result = map_retention(5000)
    assert result.original_days == 5000
    assert result.mapped_days == 3653
    assert result.was_capped is True


# --- mapped_days is always a valid CW value ---

@pytest.mark.parametrize("days", [0, 1, 2, 6, 13, 29, 59, 89, 119, 149, 179, 364, 399, 544, 730])
def test_mapped_days_always_in_valid_set(days):
    result = map_retention(days)
    assert result.mapped_days in CW_RETENTION_VALUES


# --- mapped_days >= original_days ---

@pytest.mark.parametrize("days", [0, 1, 4, 6, 8, 15, 31, 61, 91, 121, 151, 181, 366, 401, 546, 732])
def test_mapped_days_gte_original(days):
    result = map_retention(days)
    assert result.mapped_days >= days
