"""Four-location Arcade Live Globus rounds using the existing offline atlas.

The 4-hex code determines WHICH four *unlabeled* geographic markers are
shown. The host separately draws the winning marker using a private random
choice; it announces only the corresponding country/prefix clue. Thus the
code alone cannot reveal which of the four is correct. No coordinates or
answers need to be sent over RF: A-D is the existing one-byte reply.
"""
from __future__ import annotations

from dataclasses import dataclass
from datetime import datetime, timezone
from functools import lru_cache
import math
from random import Random
import time

from .geo_challenge import question_pool, distance_km

GAME_KEY = 'geography'
TYPE_ID = 5
# Bit 11 of the 12-bit nonce chooses the difficulty, remaining 11 seed the
# four geography locations. This is stable once a game code is published.
MODES = ('country', 'prefix')
PALETTE = ('#46E7B6', '#55B9FF', '#FFCB67', '#FF81AD')


@dataclass(frozen=True)
class Marker:
    lat: float
    lon: float
    answer: str  # Local reference only; never expose before reveal.
    clue: str


def mode_for_code(code: str) -> str:
    code = str(code).strip().upper()
    if len(code) != 4 or code[0] != '5' or not all(c in '0123456789ABCDEF' for c in code):
        raise ValueError('Globus Live requires a 5xxx game code')
    return MODES[(int(code, 16) >> 11) & 1]


@lru_cache(maxsize=4096)
def markers_for_code(code: str) -> tuple[Marker, ...]:
    code = str(code).strip().upper()
    mode = mode_for_code(code)
    pool = question_pool(mode)
    rng = Random((int(code,16) & 0x0FFF) ^ 0x57472A91)
    indices = list(range(len(pool)))
    rng.shuffle(indices)
    selected = []
    # Widely separated markers give players four recognizably different map
    # locations and keep the click targets apart in Ragtime's Globus UI.
    for idx in indices:
        row = pool[idx]
        if all(distance_km(row.lat,row.lon,point.lat,point.lon) >= 2500 for point in selected):
            selected.append(row)
        if len(selected) == 4:
            break
    if len(selected) != 4:
        raise ValueError('Geography atlas lacks four well separated locations')
    return tuple(Marker(round(p.lat,4),round(p.lon,4),p.answer,p.text) for p in selected)


def map_points(code: str) -> list[dict]:
    """Safe public candidate coordinates: no correct index or country label."""
    return [dict(lat=m.lat,lon=m.lon,letter=chr(65+i)) for i,m in enumerate(markers_for_code(code))]


def clue_for(code: str, answer_index: int) -> str:
    marks=markers_for_code(code)
    if not 0 <= answer_index < len(marks):
        raise ValueError('Geography answer index must be A-D')
    if mode_for_code(code) == 'prefix':
        return 'Find callsign prefix: ' + marks[answer_index].clue
    return 'Locate the country: ' + marks[answer_index].clue


def marker_near(lat, lon, code, *, max_distance_km=1100):
    """Resolve a Globus click to the nearest displayed A-D marker.

    Require proximity instead of silently turning a click anywhere into a
    guess. A click on the wrong part of the globe is never an implicit TX.
    """
    try:
        lat=float(lat);lon=float(lon)
        if not (-90<=lat<=90 and -180<=lon<=180):return None
    except (ValueError,TypeError):return None
    distances=[distance_km(lat,lon,p.lat,p.lon) for p in markers_for_code(code)]
    nearest=min(range(len(distances)),key=distances.__getitem__)
    return chr(65+nearest) if distances[nearest]<=max_distance_km else None


def _solar_subsolar(when: float | None = None) -> tuple[float, float]:
    """Approximate subsolar (lat_deg, lon_deg) for a UTC unix timestamp."""
    ts = time.time() if when is None else float(when)
    dt = datetime.fromtimestamp(ts, tz=timezone.utc)
    doy = dt.timetuple().tm_yday
    hours = dt.hour + dt.minute / 60.0 + dt.second / 3600.0
    declination = 23.44 * math.sin(math.radians((360.0 / 365.0) * (doy - 81)))
    subsolar_lon = 180.0 - hours * 15.0
    while subsolar_lon > 180.0:
        subsolar_lon -= 360.0
    while subsolar_lon < -180.0:
        subsolar_lon += 360.0
    return declination, subsolar_lon


def grey_line_points(when: float | None = None, steps: int = 72) -> list[tuple[float, float]]:
    """Return (lat, lon) pairs tracing the active solar terminator (grey-line)."""
    decl_deg, sub_lon_deg = _solar_subsolar(when)
    decl = math.radians(decl_deg)
    points: list[tuple[float, float]] = []
    if abs(math.tan(decl)) < 1e-6:
        for i in range(steps + 1):
            lat = -85.0 + 170.0 * i / steps
            lon = ((sub_lon_deg + 90.0 + 180.0) % 360.0) - 180.0
            points.append((round(lat, 2), round(lon, 2)))
        return points
    for i in range(steps + 1):
        lon = -180.0 + 360.0 * i / steps
        ha = math.radians(lon - sub_lon_deg)
        lat = math.degrees(math.atan(-math.cos(ha) / math.tan(decl)))
        points.append((round(lat, 2), round(lon, 2)))
    return points


def is_near_grey_line(
    lat: float,
    lon: float,
    when: float | None = None,
    *,
    threshold_deg: float = 12.0,
) -> bool:
    """Return True when (lat, lon) lies within threshold_deg of the solar terminator."""
    decl_deg, sub_lon_deg = _solar_subsolar(when)
    lat_r = math.radians(lat)
    decl_r = math.radians(decl_deg)
    ha_r = math.radians(lon - sub_lon_deg)
    sin_alt = math.sin(lat_r) * math.sin(decl_r) + math.cos(lat_r) * math.cos(decl_r) * math.cos(ha_r)
    alt_deg = math.degrees(math.asin(max(-1.0, min(1.0, sin_alt))))
    return abs(alt_deg) <= threshold_deg
