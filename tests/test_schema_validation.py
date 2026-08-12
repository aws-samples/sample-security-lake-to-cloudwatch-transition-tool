"""Property tests for schema validation — Property 13.

# Feature: sl2cw, Property 13: Schema Validation Rejects Invalid Input
"""

import json

import pytest
from hypothesis import given, settings
from hypothesis import strategies as st
from pydantic import ValidationError

from sl2cw.discovery.models import DiscoveryReport
from sl2cw.planning.models import GenerationPlan

# ---------------------------------------------------------------------------
# Helpers — strategies that produce structurally invalid JSON inputs
# ---------------------------------------------------------------------------

# Plain text that is not JSON at all
_random_text = st.text(min_size=1)

# A dict missing all required DiscoveryReport fields
_missing_discovery_fields = st.fixed_dictionaries({
    "extra_field": st.text(),
})

# A dict with wrong types for required DiscoveryReport fields
_wrong_type_discovery = st.fixed_dictionaries({
    "generated_at": st.integers(),          # should be str
    "account_id": st.integers(),            # should be str
    "identity_arn": st.booleans(),          # should be str
    "region": st.integers(),                # should be str
    "data_lakes": st.text(),                # should be list
    "sources": st.booleans(),               # should be list
    "subscribers": st.integers(),           # should be list
    "org_accounts": st.text(),              # should be list
    "org_units": st.integers(),             # should be list
})

# A dict missing all required GenerationPlan fields
_missing_plan_fields = st.fixed_dictionaries({
    "extra_field": st.text(),
})

# A dict with wrong types for required GenerationPlan fields
_wrong_type_plan = st.fixed_dictionaries({
    "generated_at": st.integers(),          # should be str
    "options": st.text(),                   # should be dict/PlanOptions
    "source_mappings": st.text(),           # should be list
    "retention_mappings": st.booleans(),    # should be list
    "encryption_mappings": st.integers(),   # should be list
    "subscriber_mappings": st.text(),       # should be list
})

# Combined strategy for invalid DiscoveryReport inputs
_invalid_discovery_input = (
    _random_text
    | _missing_discovery_fields.map(json.dumps)
    | _wrong_type_discovery.map(json.dumps)
)

# Combined strategy for invalid GenerationPlan inputs
_invalid_plan_input = (
    _random_text
    | _missing_plan_fields.map(json.dumps)
    | _wrong_type_plan.map(json.dumps)
)


# ---------------------------------------------------------------------------
# Property 13: Schema Validation Rejects Invalid Input — DiscoveryReport
# ---------------------------------------------------------------------------

@settings(max_examples=100)
@given(invalid_json=_invalid_discovery_input)
def test_schema_rejects_invalid_discovery_report(invalid_json: str):
    """Validates: Requirements 18.4

    For any JSON string that does not conform to the DiscoveryReport schema,
    model_validate_json() SHALL raise a ValidationError with a non-empty message.
    """
    with pytest.raises(ValidationError) as exc_info:
        DiscoveryReport.model_validate_json(invalid_json)

    assert str(exc_info.value) != ""


# ---------------------------------------------------------------------------
# Property 13: Schema Validation Rejects Invalid Input — GenerationPlan
# ---------------------------------------------------------------------------

@settings(max_examples=100)
@given(invalid_json=_invalid_plan_input)
def test_schema_rejects_invalid_generation_plan(invalid_json: str):
    """Validates: Requirements 18.4

    For any JSON string that does not conform to the GenerationPlan schema,
    model_validate_json() SHALL raise a ValidationError with a non-empty message.
    """
    with pytest.raises(ValidationError) as exc_info:
        GenerationPlan.model_validate_json(invalid_json)

    assert str(exc_info.value) != ""
