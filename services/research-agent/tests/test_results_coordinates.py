"""A stored result may hold its coordinates as [lat, lon] (what the page reader writes) or {lat, lon}.
The results page must read both: one odd row used to make the whole page fail with a 500."""

import pytest

from app.routers import latlon


@pytest.mark.parametrize(
    "evidence,expected",
    [
        ({"coordinates": [17.4353826, 78.4454494]}, (17.4353826, 78.4454494)),
        ({"coordinates": {"lat": 12.9, "lon": 80.2}}, (12.9, 80.2)),
        ({"coordinates": None}, (None, None)),
        ({}, (None, None)),
        ({"coordinates": [1]}, (None, None)),
        ({"coordinates": "12,80"}, (None, None)),
        ({"coordinates": {"lat": "x"}}, (None, None)),
    ],
)
def test_coordinates_of_any_stored_shape_never_break_the_results_page(evidence, expected) -> None:
    assert latlon(evidence) == expected
