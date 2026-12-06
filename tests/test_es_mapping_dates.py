"""Unit tests pinning ``ignore_malformed`` on date fields in the ES mappings.

Every date-typed property in ``_SHARED_MAPPINGS`` must carry
``ignore_malformed: True`` so a single unparseable value cannot cause the
whole document to be rejected by Elasticsearch.

Run with:
    pytest -m unit tests/test_es_mapping_dates.py -v
"""

from __future__ import annotations

import pytest

from api.scripts.create_es_indexes import _SHARED_MAPPINGS

pytestmark = [pytest.mark.unit]

_props: dict = _SHARED_MAPPINGS["properties"]


def test_all_date_fields_ignore_malformed() -> None:
    """Enumerated from the mapping so a newly-added date field is covered."""
    date_fields = [
        name for name, mapping in _props.items() if mapping.get("type") == "date"
    ]
    missing = [name for name in date_fields if not _props[name].get("ignore_malformed")]
    assert not missing, (
        f"Date-typed fields missing ignore_malformed: {missing}\n"
        "A malformed value in any of these rejects the entire document."
    )


def test_event_time_is_date_with_ignore_malformed() -> None:
    assert _props["event_time"]["type"] == "date"
    assert _props["event_time"]["ignore_malformed"] is True
