"""NEXRAD radar sites the pipeline reads."""

from dataclasses import dataclass
from types import MappingProxyType
from zoneinfo import ZoneInfo


@dataclass(frozen=True)
class RadarSite:
    id: str
    latitude: float
    longitude: float
    time_zone: str

    @property
    def zone(self) -> ZoneInfo:
        return ZoneInfo(self.time_zone)


# Coordinates from the NCEI Historical Observing Metadata Repository NEXRAD station list,
# https://www.ncei.noaa.gov/access/homr/file/nexrad-stations.txt (read 2026-12-13).
SITES = MappingProxyType(
    {
        site.id: site
        for site in (
            RadarSite("KMPX", 44.848889, -93.565528, "America/Chicago"),
            RadarSite("KFSD", 43.587778, -96.729444, "America/Chicago"),
            RadarSite("KDMX", 41.7312, -93.722869, "America/Chicago"),
            RadarSite("KARX", 43.822778, -91.191111, "America/Chicago"),
        )
    }
)
