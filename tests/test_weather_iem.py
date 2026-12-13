from datetime import UTC, datetime
from pathlib import Path
from urllib.parse import parse_qs, urlsplit

import pytest

from warbler_fallout.weather.iem import IemFormatError, SkyLayer, hourly_url, parse_hourly

FIXTURE = Path(__file__).parent / "fixtures" / "iem_msp_2024-05-21.csv"
STARTS_AT = datetime(2024, 5, 20, 17, tzinfo=UTC)
ENDS_AT = datetime(2024, 5, 23, tzinfo=UTC)
URL = "https://example.test/asos.py"
HEADER = "station,valid,tmpf,sknt,drct,p01i,alti,skyc1,skyc2,skyc3,skyc4,skyl1,skyl2,skyl3,skyl4\n"


def test_hourly_url_asks_for_routine_reports_in_utc() -> None:
    query = parse_qs(urlsplit(hourly_url("MSP", STARTS_AT, ENDS_AT)).query)
    assert query["station"] == ["MSP"]
    assert query["sts"] == ["2024-05-20T17:00Z"]
    assert query["ets"] == ["2024-05-23T00:00Z"]
    assert query["report_type"] == ["3"]
    assert "p01i" in query["data"]


def test_parse_hourly_reads_a_recorded_response() -> None:
    observations = parse_hourly(FIXTURE.read_bytes(), URL, "MSP", STARTS_AT, ENDS_AT)
    assert len(observations) == 36
    dawn = next(
        o for o in observations if o.observed_at == datetime(2024, 5, 21, 10, 53, tzinfo=UTC)
    )
    assert dawn.temperature_f == 64.0
    assert dawn.wind_speed_kt == 5.0
    assert dawn.wind_direction_deg == 110.0
    assert dawn.precip_in == 0.0
    assert dawn.altimeter_inhg == 29.70
    assert dawn.sky == (
        SkyLayer("FEW", 5000.0),
        SkyLayer("SCT", 6000.0),
        SkyLayer("OVC", 22000.0),
    )


def test_parse_hourly_reads_missing_as_none() -> None:
    body = HEADER + "MSP,2024-05-21 00:53,M,M,M,M,M,M,M,M,M,M,M,M,M\n"
    (observation,) = parse_hourly(body.encode(), URL, "MSP", STARTS_AT, ENDS_AT)
    assert observation.temperature_f is None
    assert observation.precip_in is None
    assert observation.sky == ()


@pytest.mark.parametrize(
    ("body", "detail"),
    [
        pytest.param("station,valid,tmpf\nMSP,2024-05-21 00:53,61\n", "columns", id="columns"),
        pytest.param(
            HEADER + "FCM,2024-05-21 00:53,61,1,1,0,30,M,M,M,M,M,M,M,M\n",
            "station 'FCM'",
            id="station",
        ),
        pytest.param(
            HEADER + "MSP,2024-05-21 00:53,61,1,1,0,30,M,M,M,M,M,M,M\n",
            "wrong field count",
            id="short-row",
        ),
        pytest.param(
            HEADER + "MSP,2024-05-21 00:53,61,1,1,0,30,M,M,M,M,M,M,M,M,M\n",
            "wrong field count",
            id="long-row",
        ),
        pytest.param(
            HEADER + "MSP,2024-05-21 00:53,T,1,1,0,30,M,M,M,M,M,M,M,M\n",
            "unreadable value 'T'",
            id="value",
        ),
        pytest.param(
            HEADER + "MSP,2024-05-23 00:53,61,1,1,0,30,M,M,M,M,M,M,M,M\n",
            "outside the window",
            id="window",
        ),
    ],
)
def test_parse_hourly_rejects_an_unexpected_download(body: str, detail: str) -> None:
    with pytest.raises(IemFormatError, match=detail) as error:
        parse_hourly(body.encode(), URL, "MSP", STARTS_AT, ENDS_AT)
    assert error.value.url == URL
