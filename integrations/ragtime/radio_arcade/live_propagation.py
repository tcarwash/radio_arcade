"""Real-time space weather propagation modifiers and 2-byte wire packing."""
from __future__ import annotations

from dataclasses import dataclass
import json
from pathlib import Path
import time
from urllib.request import Request, urlopen

SFI_URL = "https://services.swpc.noaa.gov/products/summary/10cm-flux.json"
KP_URL = "https://services.swpc.noaa.gov/products/noaa-planetary-k-index.json"
CACHE_TTL_SECONDS = 3600

FLARE_LABELS = ("None", "C-class", "M-class", "X-class")

OVERRIDE_PRESETS = {
    "live": ("Live NOAA", None),
    "storm": ("Sim Storm", (120, 6, 0, True)),
    "blackout": ("Sim Blackout", (140, 4, 2, True)),
    "high_flux": ("Sim High Flux", (185, 2, 0, True)),
    "quiet": ("Sim Quiet", (75, 1, 0, True)),
}

_MODIFIER_LABELS = {
    "BLACKOUT": "BLACKOUT 2x",
    "STORM": "STORM 2x",
    "HIGH_FLUX": "HIGH FLUX 1.5x",
    "QUIET_QRP": "QUIET QRP 1.25x",
    "NORMAL": "NORMAL 1x",
}

_MEMORY_CACHE: tuple[float, "PropagationState"] | None = None


@dataclass(frozen=True)
class PropagationState:
    """Compact 16-bit space weather state shared across live game rounds."""

    sfi: int = 100
    kp: int = 2
    flare: int = 0
    simulated: bool = False

    def __post_init__(self) -> None:
        object.__setattr__(self, "sfi", max(0, min(511, int(self.sfi))))
        object.__setattr__(self, "kp", max(0, min(9, int(self.kp))))
        object.__setattr__(self, "flare", max(0, min(3, int(self.flare))))
        object.__setattr__(self, "simulated", bool(self.simulated))

    @property
    def modifier(self) -> tuple[str, float, str]:
        """Return (code, score_multiplier, ui_theme) in priority order."""
        if self.flare >= 2:
            return ("BLACKOUT", 2.0, "flare")
        if self.kp >= 5:
            return ("STORM", 2.0, "storm")
        if self.sfi >= 150:
            return ("HIGH_FLUX", 1.5, "flux")
        if self.kp <= 2 and self.sfi < 100:
            return ("QUIET_QRP", 1.25, "quiet")
        return ("NORMAL", 1.0, "normal")

    @property
    def code(self) -> str:
        return self.modifier[0]

    @property
    def multiplier(self) -> float:
        return self.modifier[1]

    @property
    def theme(self) -> str:
        return self.modifier[2]

    @property
    def label(self) -> str:
        return _MODIFIER_LABELS[self.code]

    def pill_text(self) -> str:
        base = f"SFI {self.sfi} · Kp {self.kp} · {self.label}"
        return f"{base} [SIM]" if self.simulated else base

    def pack_int(self) -> int:
        return (
            (self.sfi & 0x1FF)
            | ((self.kp & 0x0F) << 9)
            | ((self.flare & 0x03) << 13)
            | ((1 if self.simulated else 0) << 15)
        )

    def pack(self) -> bytes:
        return self.pack_int().to_bytes(2, "big")

    @classmethod
    def unpack_int(cls, word: int) -> "PropagationState":
        if not 0 <= int(word) <= 0xFFFF:
            raise ValueError("Propagation word must be an unsigned 16-bit integer")
        word = int(word)
        sfi = word & 0x1FF
        kp = min(9, (word >> 9) & 0x0F)
        flare = (word >> 13) & 0x03
        simulated = bool((word >> 15) & 0x01)
        return cls(sfi=sfi, kp=kp, flare=flare, simulated=simulated)

    @classmethod
    def unpack(cls, data: bytes) -> "PropagationState":
        if not isinstance(data, (bytes, bytearray)) or len(data) != 2:
            raise ValueError("Propagation payload must be exactly 2 bytes")
        return cls.unpack_int(int.from_bytes(data, "big"))

    def to_dict(self) -> dict:
        code, mult, theme = self.modifier
        return {
            "sfi": self.sfi,
            "kp": self.kp,
            "flare": self.flare,
            "flare_label": FLARE_LABELS[self.flare],
            "simulated": self.simulated,
            "modifier": code,
            "multiplier": mult,
            "theme": theme,
            "label": self.label,
            "pill_text": self.pill_text(),
            "packed": f"{self.pack_int():04X}",
        }

    @classmethod
    def from_dict(cls, data: dict | None) -> "PropagationState":
        if not isinstance(data, dict):
            return cls()
        return cls(
            sfi=data.get("sfi", 100),
            kp=data.get("kp", 2),
            flare=data.get("flare", 0),
            simulated=data.get("simulated", False),
        )


def override_state(key: str | None) -> PropagationState | None:
    """Return a PropagationState for a host override preset, or None for live NOAA."""
    if not key or key == "live":
        return None
    entry = OVERRIDE_PRESETS.get(str(key).strip().lower())
    if entry is None or entry[1] is None:
        return None
    sfi, kp, flare, sim = entry[1]
    return PropagationState(sfi=sfi, kp=kp, flare=flare, simulated=sim)


def _parse_sfi(payload: object) -> int | None:
    if isinstance(payload, dict):
        raw = payload.get("Flux") if "Flux" in payload else payload.get("flux")
        if raw is not None:
            return round(float(raw))
    elif isinstance(payload, list) and payload:
        return _parse_sfi(payload[-1])
    return None


def _parse_kp(payload: object) -> int | None:
    if isinstance(payload, list) and payload:
        last = payload[-1]
        if isinstance(last, dict):
            raw = last.get("Kp") if "Kp" in last else last.get("kp")
            if raw is not None:
                return round(float(raw))
        elif isinstance(last, list) and len(last) >= 2:
            # SWPC table format: header row followed by [time_tag, Kp, ...]
            return round(float(last[1]))
    elif isinstance(payload, dict):
        raw = payload.get("Kp") if "Kp" in payload else payload.get("kp")
        if raw is not None:
            return round(float(raw))
    return None


def _fetch_json(url: str, timeout: float = 5.0) -> object:
    req = Request(url, headers={"Accept": "application/json", "User-Agent": "RadioArcade/1"})
    with urlopen(req, timeout=timeout) as response:
        return json.loads(response.read().decode("utf-8"))


def fetch_noaa_state(
    *,
    force: bool = False,
    cache_path: str | Path | None = None,
    timeout: float = 5.0,
    now: float | None = None,
) -> PropagationState:
    """Poll NOAA SWPC endpoints hourly with local caching and safe fallback defaults."""
    global _MEMORY_CACHE
    current_time = time.time() if now is None else now
    if not force and _MEMORY_CACHE is not None:
        cached_at, cached_state = _MEMORY_CACHE
        if 0 <= current_time - cached_at < CACHE_TTL_SECONDS:
            return cached_state

    path = Path(cache_path) if cache_path is not None else None
    if not force and path is not None and path.is_file():
        try:
            saved = json.loads(path.read_text(encoding="utf-8"))
            if 0 <= current_time - float(saved.get("fetched_at", 0)) < CACHE_TTL_SECONDS:
                state = PropagationState.from_dict(saved.get("state"))
                _MEMORY_CACHE = (float(saved["fetched_at"]), state)
                return state
        except (OSError, ValueError, TypeError):
            pass

    default_state = _MEMORY_CACHE[1] if _MEMORY_CACHE is not None else PropagationState()
    sfi: int | None = None
    kp: int | None = None
    try:
        sfi = _parse_sfi(_fetch_json(SFI_URL, timeout=timeout))
    except Exception:
        sfi = None
    try:
        kp = _parse_kp(_fetch_json(KP_URL, timeout=timeout))
    except Exception:
        kp = None

    if sfi is None and kp is None:
        return default_state

    state = PropagationState(
        sfi=sfi if sfi is not None else default_state.sfi,
        kp=kp if kp is not None else default_state.kp,
        flare=0,
        simulated=False,
    )
    _MEMORY_CACHE = (current_time, state)
    if path is not None:
        try:
            path.parent.mkdir(parents=True, exist_ok=True)
            path.write_text(
                json.dumps({"fetched_at": current_time, "state": state.to_dict()}),
                encoding="utf-8",
            )
        except OSError:
            pass
    return state
