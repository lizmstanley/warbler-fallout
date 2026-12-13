from datetime import UTC, date, datetime, timedelta

import pytest

from warbler_fallout.radar.night import night_of, nights_between
from warbler_fallout.radar.sites import SITES

KMPX = SITES["KMPX"]
TOLERANCE = timedelta(minutes=2)


# Expected times: U.S. Naval Observatory sun table for the KMPX coordinates, in UTC.
@pytest.mark.parametrize(
    ("local_date", "sunset", "sunrise"),
    [
        pytest.param(
            date(2024, 5, 15),
            datetime(2024, 5, 16, 1, 37, tzinfo=UTC),
            datetime(2024, 5, 16, 10, 44, tzinfo=UTC),
            id="spring",
        ),
        pytest.param(
            date(2024, 12, 21),
            datetime(2024, 12, 21, 22, 36, tzinfo=UTC),
            datetime(2024, 12, 22, 13, 50, tzinfo=UTC),
            id="winter-solstice",
        ),
        pytest.param(
            date(2024, 3, 9),
            datetime(2024, 3, 10, 0, 13, tzinfo=UTC),
            datetime(2024, 3, 10, 12, 35, tzinfo=UTC),
            id="daylight-saving-starts",
        ),
    ],
)
def test_night_runs_from_published_sunset_to_next_sunrise(
    local_date: date, sunset: datetime, sunrise: datetime
) -> None:
    night = night_of(KMPX, local_date)

    assert abs(night.start - sunset) <= TOLERANCE
    assert abs(night.end - sunrise) <= TOLERANCE


def test_night_that_crosses_utc_midnight_spans_two_archive_days() -> None:
    night = night_of(KMPX, date(2024, 12, 21))

    assert night.utc_days() == (date(2024, 12, 21), date(2024, 12, 22))


def test_night_after_utc_midnight_spans_one_archive_day() -> None:
    night = night_of(KMPX, date(2024, 5, 15))

    assert night.utc_days() == (date(2024, 5, 16),)


def test_night_contains_sunset_but_not_sunrise() -> None:
    night = night_of(KMPX, date(2024, 12, 21))

    assert night.contains(night.start)
    assert not night.contains(night.end)
    assert not night.contains(night.start - timedelta(seconds=1))


def test_nights_between_includes_both_ends() -> None:
    nights = nights_between(KMPX, date(2024, 12, 30), date(2025, 1, 1))

    assert [night.local_date for night in nights] == [
        date(2024, 12, 30),
        date(2024, 12, 31),
        date(2025, 1, 1),
    ]
