"""Drop-in replacement for boto3 service clients that reads from fixture JSON files.

Used by the SL2CW Gym to inject pre-built API responses into the discovery
pipeline without calling real AWS APIs. Activated when ``SL2CW_FIXTURE_DIR``
is set in the environment.
"""

from __future__ import annotations

import json
from pathlib import Path
from typing import Any, Iterator

import botocore.exceptions


class FixtureClient:
    """A fake boto3 service client that loads responses from JSON fixture files.

    Constructor args:
        service: The AWS service name (e.g. ``"sts"``, ``"securitylake"``).
        fixture_dir: Path to the directory containing fixture JSON files.

    Fixture file naming convention::

        {service}_{snake_case_operation}.json

    If the loaded JSON contains a top-level ``"Error"`` key, a
    :class:`botocore.exceptions.ClientError` is raised with that error's
    ``Code`` and ``Message``.
    """

    def __init__(self, service: str, fixture_dir: str) -> None:
        self._service = service
        self._fixture_dir = Path(fixture_dir)

    def _fixture_path(self, operation: str) -> Path:
        """Return the path to the fixture file for the given operation."""
        filename = f"{self._service}_{operation}.json"
        return self._fixture_dir / filename

    def _load(self, operation: str) -> dict[str, Any]:
        """Load a fixture JSON file, raising ``ClientError`` on error fixtures."""
        path = self._fixture_path(operation)
        with open(path, "r") as f:
            data = json.load(f)

        if "Error" in data:
            error_info = data["Error"]
            raise botocore.exceptions.ClientError(
                error_response={
                    "Error": {
                        "Code": error_info.get("Code", "UnknownError"),
                        "Message": error_info.get("Message", ""),
                    }
                },
                operation_name=operation,
            )

        return data

    # Paginated operations and their result keys
    _PAGINATED_OPS: dict[str, str] = {
        "list_log_sources": "sources",
        "list_subscribers": "subscribers",
        "list_accounts": "Accounts",
        "list_organizational_units_for_parent": "OrganizationalUnits",
    }

    def get_paginator(self, operation: str) -> FixturePaginator:
        """Return a :class:`FixturePaginator` for the given operation.

        The fixture file is loaded immediately; if it contains an ``"Error"``
        key, :class:`botocore.exceptions.ClientError` is raised here (matching
        the behavior of a real paginator that fails on the first page).
        """
        data = self._load(operation)
        result_key = self._PAGINATED_OPS.get(operation, operation)

        if operation == "list_organizational_units_for_parent":
            # The OU fixture is a dict keyed by parent ID, each value having
            # an "OrganizationalUnits" list.
            return FixturePaginator(data, result_key, keyed=True)

        items = data.get(result_key, [])
        return FixturePaginator(items, result_key, keyed=False)

    def __getattr__(self, name: str):
        """Dispatch any method call to loading the corresponding fixture file.

        For example, ``client.list_data_lakes()`` loads
        ``{service}_list_data_lakes.json``.
        """

        def _method_stub(**kwargs: Any) -> dict[str, Any]:
            return self._load(name)

        return _method_stub


class FixturePaginator:
    """A single-page paginator that yields fixture data.

    For ``list_organizational_units_for_parent``, the fixture data is a dict
    keyed by ``ParentId``. The paginator looks up ``kwargs["ParentId"]`` and
    yields the OUs for that parent.
    """

    def __init__(self, data: Any, result_key: str, keyed: bool = False) -> None:
        self._data = data
        self._result_key = result_key
        self._keyed = keyed

    def paginate(self, **kwargs: Any) -> Iterator[dict[str, Any]]:
        """Yield a single page of results."""
        if self._keyed:
            parent_id = kwargs.get("ParentId", "")
            parent_entry = self._data.get(parent_id, {})
            items = parent_entry.get(self._result_key, [])
            yield {self._result_key: items}
        else:
            yield {self._result_key: self._data}
