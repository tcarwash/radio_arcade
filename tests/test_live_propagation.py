"""Tests for Live Propagation Modifiers, 2-byte wire format, Streak Scoring, and Cues."""
from __future__ import annotations

import time
from unittest.mock import patch

import pytest

from radio_arcade.dx_world_scores import WorldScoreboard
from radio_arcade.live_broadcast import pack_round_header, presentation_model, unpack_round_header
from radio_arcade.live_cues import public_cue, visual_cues
from radio_arcade.live_games import LiveGames, submission
from radio_arcade.live_geography import grey_line_points, is_near_grey_line
from radio_arcade.live_presentation import streak_badge_model, weather_pill_model
from radio_arcade.live_progression import PlayerStreak, compute_round_points, streak_multiplier
from radio_arcade.live_propagation import PropagationState, fetch_noaa_state, override_state
from radio_arcade.live_sounds import CueEvents, pcm
from radio_arcade.live_trivia_bank import is_storm_weighted_question, select_trivia_index


def test_propagation_pack_unpack_roundtrip():
    cases = [
        PropagationState(sfi=0, kp=0, flare=0, simulated=False),
        PropagationState(sfi=511, kp=9, flare=3, simulated=True),
        PropagationState(sfi=155, kp=5, flare=1, simulated=False),
        PropagationState(sfi=75, kp=1, flare=2, simulated=True),
    ]
    for state in cases:
        packed = state.pack()
        assert len(packed) == 2
        assert PropagationState.unpack(packed) == state

    with pytest.raises(ValueError):
        PropagationState.unpack(b"\x00")
    with pytest.raises(ValueError):
        PropagationState.unpack(b"\x00\x00\x00")


def test_broadcast_round_header_pack_unpack():
    state = PropagationState(sfi=185, kp=2, flare=0, simulated=True)
    header = pack_round_header("1ABC", state)
    assert len(header) == 4
    code_int, decoded = unpack_round_header(header)
    assert code_int == 0x1ABC
    assert decoded == state

    legacy_code, legacy_prop = unpack_round_header(b"\x1A\xBC")
    assert legacy_code == 0x1ABC
    assert legacy_prop is None


def test_modifier_priority_and_themes():
    # Priority 1: BLACKOUT (flare >= 2) beats STORM (kp >= 5) and HIGH_FLUX (sfi >= 150)
    blackout = PropagationState(sfi=200, kp=7, flare=2, simulated=True)
    assert blackout.modifier == ("BLACKOUT", 2.0, "flare")
    assert blackout.pill_text() == "SFI 200 · Kp 7 · BLACKOUT 2x [SIM]"

    # Priority 2: STORM (kp >= 5) beats HIGH_FLUX (sfi >= 150)
    storm = PropagationState(sfi=155, kp=5, flare=1, simulated=False)
    assert storm.modifier == ("STORM", 2.0, "storm")
    assert storm.pill_text() == "SFI 155 · Kp 5 · STORM 2x"

    # Priority 3: HIGH_FLUX (sfi >= 150)
    flux = PropagationState(sfi=150, kp=4, flare=0, simulated=False)
    assert flux.modifier == ("HIGH_FLUX", 1.5, "flux")

    # Priority 4: QUIET_QRP (kp <= 2 and sfi < 100)
    quiet = PropagationState(sfi=99, kp=2, flare=0, simulated=False)
    assert quiet.modifier == ("QUIET_QRP", 1.25, "quiet")

    # Priority 5: NORMAL fallback
    normal = PropagationState(sfi=120, kp=3, flare=0, simulated=False)
    assert normal.modifier == ("NORMAL", 1.0, "normal")


def test_fetch_noaa_state_caching_and_fallback(tmp_path):
    cache_file = tmp_path / "noaa.json"
    with patch("radio_arcade.live_propagation._MEMORY_CACHE", None), patch(
        "radio_arcade.live_propagation._fetch_json",
        side_effect=[{"Flux": "162"}, [["time_tag", "Kp"], ["2026-12-10", "5.33"]]],
    ) as mock_fetch:
        st = fetch_noaa_state(force=True, cache_path=cache_file, now=1000.0)
        assert st == PropagationState(sfi=162, kp=5, flare=0, simulated=False)
        assert mock_fetch.call_count == 2
        # Cached within 1 hour
        st2 = fetch_noaa_state(cache_path=cache_file, now=2000.0)
        assert st2 == st
        assert mock_fetch.call_count == 2

    # Fallback when network fails
    with patch("radio_arcade.live_propagation._MEMORY_CACHE", None), patch(
        "radio_arcade.live_propagation._fetch_json", side_effect=OSError("offline")
    ):
        fallback = fetch_noaa_state(force=True, now=5000.0)
        assert fallback == PropagationState(sfi=100, kp=2, flare=0, simulated=False)


def test_streak_multiplier_and_combined_scoring():
    assert streak_multiplier(0) == 1.0
    assert streak_multiplier(1) == 1.0
    assert streak_multiplier(2) == 1.1
    assert streak_multiplier(4) == 1.3
    assert streak_multiplier(11) == 2.0
    assert streak_multiplier(20) == 2.0

    ps = PlayerStreak()
    assert ps.badge_text() is None
    ps.record(True)
    assert ps.current_streak == 1
    assert ps.badge_text() is None
    for _ in range(3):
        ps.record(True)
    assert ps.current_streak == 4
    assert ps.best_streak == 4
    assert ps.badge_text() == "STREAK 4 (1.3x)"

    breakdown = compute_round_points(100, ps, 2.0)
    assert breakdown == {
        "base": 100,
        "streak": 4,
        "streak_mult": 1.3,
        "prop_mult": 2.0,
        "total": 260,
    }

    ps.record(False)
    assert ps.current_streak == 0
    assert ps.best_streak == 4
    assert ps.badge_text() is None


def test_live_games_streaks_and_prop_modifiers(tmp_path):
    now = [1000.0]
    games = LiveGames(tmp_path / "live.sqlite3", clock=lambda: now[0])
    try:
        games.start(mode="manual", game="trivia", prop_override="storm")
        snap = games.snapshot()
        assert snap["prop"]["modifier"] == "STORM"
        assert snap["prop"]["multiplier"] == 2.0
        assert snap["prop"]["simulated"] is True

        # Round 1: K1ABC answers correctly, N0XYZ answers wrong
        r1 = games._active()[1]
        c1 = f"{r1['code']:04X}"
        right1 = "ABCD"[r1["correct"]]
        wrong1 = "ABCD"[(r1["correct"] + 1) % 4]
        assert games.receive(submission("K1ABC", c1, right1))
        assert games.receive(submission("N0XYZ", c1, wrong1))
        assert games.reveal()

        snap1 = games.snapshot()
        assert snap1["streaks"]["K1ABC"]["current_streak"] == 1
        assert snap1["streaks"]["N0XYZ"]["current_streak"] == 0
        # 100 * 1.0 (streak 1) * 2.0 (STORM) = 200
        assert snap1["game"] == [{"callsign": "K1ABC", "points": 200}]

        # Round 2: K1ABC answers correctly again -> streak 2 (1.1x) * 2.0 (STORM) = 220
        now[0] += 10
        assert games.next_round("trivia")
        r2 = games._active()[1]
        c2 = f"{r2['code']:04X}"
        right2 = "ABCD"[r2["correct"]]
        assert games.receive(submission("K1ABC", c2, right2))
        assert games.reveal()

        snap2 = games.snapshot()
        assert snap2["streaks"]["K1ABC"]["current_streak"] == 2
        assert snap2["streaks"]["K1ABC"]["badge_text"] == "STREAK 2 (1.1x)"
        k1_award = snap2["last_result"]["breakdown"]["K1ABC"]
        assert k1_award["base"] == 100
        assert k1_award["streak"] == 2
        assert k1_award["streak_mult"] == 1.1
        assert k1_award["prop_mult"] == 2.0
        assert k1_award["total"] == 220
        assert snap2["game"][0]["points"] == 420
    finally:
        games.close()


def test_cues_sounds_presentation_and_hooks(tmp_path):
    # Audio & visual cues
    events = CueEvents()
    s1 = {"active": True, "round": {"code": "1AAA", "entries": []}, "prop": {"theme": "normal"}, "streaks": {}}
    assert events.update(s1) is None  # no replay on startup

    s2 = {"active": True, "round": {"code": "1AAA", "entries": []}, "prop": {"theme": "storm"}, "streaks": {"K1ABC": {"current_streak": 3}}}
    assert events.update(s2) == "storm"
    assert len(pcm("storm")) > 0
    assert len(pcm("flare")) > 0
    assert len(pcm("flux")) > 0
    assert len(pcm("streak_3")) > 0

    vc = visual_cues(s1, s2, callsign="K1ABC")
    assert any(c["event"] == "storm" for c in vc)
    assert any(c["event"] == "streak_3" for c in vc)

    # Presentation helpers
    pill = weather_pill_model({"prop": override_state("high_flux").to_dict()})
    assert pill is not None and pill["theme"] == "flux"
    assert streak_badge_model({"streaks": {"K1ABC": {"current_streak": 1}}}, "K1ABC") is None
    assert streak_badge_model({"streaks": {"K1ABC": {"current_streak": 5, "multiplier": 1.4}}}, "K1ABC")["current_streak"] == 5

    # Grey-line & storm trivia weighting
    pts = grey_line_points(1700000000.0)
    assert len(pts) > 10
    assert isinstance(is_near_grey_line(pts[0][0], pts[0][1], 1700000000.0), bool)
    storm_state = override_state("storm")
    idx = select_trivia_index(set(), prop_state=storm_state)
    assert isinstance(idx, int)
    assert is_storm_weighted_question("How does solar flare affect HF propagation?")

    # presentation_model & public_cue pass prop through
    cue = public_cue({"active": True, "round": {"code": "1AAA", "choices": ["A", "B"]}, "prop": storm_state.to_dict()})
    assert cue["prop"]["modifier"] == "STORM"
    pm = presentation_model({"prop": storm_state.to_dict(), "streaks": {"K1ABC": {"current_streak": 3}}})
    assert pm["prop"]["modifier"] == "STORM"
    assert pm["streaks"]["K1ABC"]["current_streak"] == 3

    # DX WorldScoreboard SFI/Kp tagging
    ws = WorldScoreboard(tmp_path / "world.sqlite3")
    try:
        res = ws.ingest({
            "format": 1,
            "scoring_version": 2,
            "reporter": "W1AW",
            "scores": [{"player": "K1ABC", "game_id": 1, "score": 250, "source": "witnessed", "sfi": 155, "kp": 5}],
        })
        assert res["accepted"] == 1
        board = ws.leaderboard()
        assert board["scores"][0]["sfi"] == 155
        assert board["scores"][0]["kp"] == 5
    finally:
        ws.close()
