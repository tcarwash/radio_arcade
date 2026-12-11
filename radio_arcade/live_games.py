"""Persistent one-way live game host; no network or RF operations here."""
from __future__ import annotations
import json
import math
import random
import re
import secrets
import sqlite3
import threading
import time
from .wire import Kind, Packet
from .live_round_codes import new_typed_code, next_candidate, NONCE_SIZE, split_code
from .live_extended import make_descriptor,format_extended
from .live_geography import clue_for, map_points, mode_for_code, markers_for_code, is_near_grey_line
from .live_dx import encode_grid, decode_grid, distance_km, dx_points, valid_position
from .live_presets import resolve_timing
from .live_progression import (
    multiplier, team_for, earned_badges, barricade, ACTIONS, TEAMS,
    BARRICADE_PROMPT, SKY_SHAPES, PlayerStreak, compute_round_points,
)
from .live_propagation import PropagationState, OVERRIDE_PRESETS, override_state, fetch_noaa_state

TRIVIA = 20
POINTS = 100
DEFAULT_MINUTES = 60
REVEAL_SECONDS = 90
GEO_RECENT_ROUNDS = 40
# Pinned NCVEC public-domain pools, excluding figure-dependent questions.
# The ordering is frozen because extended codes reconstruct questions offline.
from .live_trivia_bank import trivia_questions, TRIVIA_PERMUTATIONS, select_trivia_index
QUESTIONS = trivia_questions()

def submission(source, code, answer, grid=None):
    short,_descriptor=split_code(code)
    if answer not in ("A","B","C","D"):
        raise ValueError("Choose A, B, C or D")
    return Packet(TRIVIA,Kind.LIVE_SUBMISSION,int(short,16),0,0,source,"*",bytes((ord(answer)-65,))+(encode_grid(grid) if grid else b""))

# A game supplies a title, round generator, and scoring rule. The transport
# knows only the round code and A-D choice; it does not know the game rules.
def trivia_round(seen, *, prop_state=None):
    index = select_trivia_index(seen, prop_state=prop_state)
    order = list(random.choice(TRIVIA_PERMUTATIONS))
    return index, QUESTIONS[index][0], [QUESTIONS[index][1+i] for i in order], order.index(0)

def minority_round(seen):
    return -1, "Choose the least popular option!", ["Diamond", "Moon", "Star", "Lightning"], -1

def trivia_winners(correct, counts):
    return [correct]

def minority_winners(correct, counts):
    occupied = [n for n in counts if n]
    if len(occupied) < 2 or len(set(occupied)) == 1:
        return []
    return [i for i, n in enumerate(counts) if n == min(occupied)]

GAMES = {
    "trivia": ("Amateur Radio Trivia", trivia_round, trivia_winners),
    "minority": ("Minority Rules", minority_round, minority_winners),
    "geography": ("Globus Geography", None, trivia_winners),
    "dx_checkin": ("DX Challenge · Longest Check-In", None, lambda _c,_n: []),
    "barricade": ("Barricade · Cyan vs Amber", lambda _seen:(-1,BARRICADE_PROMPT,list(ACTIONS),-1), lambda _c,_n: []),
    "qrp": ("QRP Challenge · Whisper Wins", lambda _seen:(-1,"Lowest successfully decoded SNR wins.",["Check in"],-1), lambda _c,_n: []),
}
MODES = ("fixed", "party", "manual")
TEAM_GAMES = frozenset({"barricade"})
# Keep experimental games available for manual hosting without offering them
# in automatic party ballots or selecting them as automatic fallbacks.
ROTATION_PAUSED = frozenset({"barricade"})
TEAM_ACTIVITY_SECONDS = 60 * 60


class LiveGames:
    def __init__(self, path, clock=time.time, *, prop_fetcher=None):
        self.clock = clock
        self.prop_fetcher = prop_fetcher
        self.lock = threading.RLock()
        self.db = sqlite3.connect(path, check_same_thread=False)
        self.db.row_factory = sqlite3.Row
        with self.db:
            self.db.executescript("""
                CREATE TABLE IF NOT EXISTS live_events(id TEXT PRIMARY KEY, started REAL, ended REAL, minutes INTEGER);
                CREATE TABLE IF NOT EXISTS live_rounds(code INTEGER PRIMARY KEY, event TEXT, question INTEGER, choices TEXT, correct INTEGER, deadline REAL, revealed REAL);
                CREATE TABLE IF NOT EXISTS live_entries(code INTEGER, callsign TEXT, answer INTEGER, received REAL, PRIMARY KEY(code,callsign));
            """)
            self.db.executescript("""
                CREATE TABLE IF NOT EXISTS live_receptions(
                    code INTEGER, callsign TEXT, receiver TEXT, band TEXT, received REAL,
                    PRIMARY KEY(code,callsign,receiver,band));
                CREATE TABLE IF NOT EXISTS live_achievements(
                    id INTEGER PRIMARY KEY, event TEXT, code INTEGER, callsign TEXT,
                    title TEXT, detail TEXT, created REAL);
            """)
            self.db.executescript("""
                CREATE TABLE IF NOT EXISTS live_dx_checkins(
                    code INTEGER, callsign TEXT, grid TEXT NOT NULL, received REAL,
                    PRIMARY KEY(code,callsign));
                CREATE TABLE IF NOT EXISTS live_dx_receptions(
                    code INTEGER, callsign TEXT, receiver TEXT, band TEXT, grid TEXT,
                    receiver_lat REAL, receiver_lon REAL, distance_km REAL, received REAL,
                    PRIMARY KEY(code,callsign,receiver,band));
            """)
            self.db.executescript("""
                CREATE TABLE IF NOT EXISTS live_last_heard(
                    event TEXT, callsign TEXT, heard REAL NOT NULL,
                    PRIMARY KEY(event,callsign));
                CREATE TABLE IF NOT EXISTS live_snr_best(
                    code INTEGER, callsign TEXT, receiver TEXT, band TEXT, snr REAL NOT NULL,
                    PRIMARY KEY(code,callsign,receiver,band));
                CREATE TABLE IF NOT EXISTS live_qrp_best(
                    code INTEGER, callsign TEXT, snr REAL NOT NULL, receiver TEXT, band TEXT,
                    PRIMARY KEY(code,callsign));
                CREATE TABLE IF NOT EXISTS live_answer_grids(
                    code INTEGER, callsign TEXT, grid TEXT NOT NULL,
                    PRIMARY KEY(code,callsign));
                CREATE TABLE IF NOT EXISTS live_answer_distances(
                    code INTEGER, callsign TEXT, receiver TEXT, band TEXT, km REAL NOT NULL,
                    PRIMARY KEY(code,callsign,receiver,band));
            """)
            self._migrate("live_events", {
                "mode": "TEXT NOT NULL DEFAULT 'fixed'",
                "game_key": "TEXT NOT NULL DEFAULT 'trivia'",
                "ends_at": "REAL",
                "bands": "TEXT NOT NULL DEFAULT '[]'",
                "band": "TEXT",
                "vote_minutes": "INTEGER NOT NULL DEFAULT 10",
                "reveal_seconds": "INTEGER NOT NULL DEFAULT 90",
                "timing_preset": "TEXT NOT NULL DEFAULT 'custom'",
                "prop_override": "TEXT",
            })
            self._migrate("live_rounds", {
                "game_key": "TEXT NOT NULL DEFAULT 'trivia'",
                "prompt": "TEXT",
                "ordinal": "INTEGER NOT NULL DEFAULT 0",
                "options": "TEXT",
                "winners": "TEXT",
                "descriptor": "INTEGER",
                "prop_packed": "INTEGER",
            })

    def _migrate(self, table, columns):
        present = {r[1] for r in self.db.execute("PRAGMA table_info(" + table + ")")}
        for name, definition in columns.items():
            if name not in present:
                self.db.execute(f"ALTER TABLE {table} ADD COLUMN {name} {definition}")

    def _resolve_prop(self, event=None) -> PropagationState:
        override = event["prop_override"] if event and "prop_override" in event.keys() else None
        if override and override != "live":
            preset = override_state(override)
            if preset is not None:
                return preset
        if self.prop_fetcher is not None:
            return self.prop_fetcher()
        if override == "live":
            return fetch_noaa_state()
        return PropagationState()

    def _round_prop(self, r) -> PropagationState:
        if r is not None and "prop_packed" in r.keys() and r["prop_packed"] is not None:
            return PropagationState.unpack_int(r["prop_packed"])
        return PropagationState()

    def set_prop_override(self, mode: str | None) -> PropagationState:
        if mode is not None and mode not in OVERRIDE_PRESETS:
            raise ValueError(f"Unknown band weather override: {mode!r}")
        with self.lock, self.db:
            e, r = self._active()
            if not e or e["ended"] is not None:
                raise ValueError("No active live event")
            self.db.execute("UPDATE live_events SET prop_override=? WHERE id=?", (mode, e["id"]))
            prop = self._resolve_prop(self._event())
            if r is not None and r["revealed"] is None:
                self.db.execute("UPDATE live_rounds SET prop_packed=? WHERE code=?", (prop.pack_int(), r["code"]))
            return prop
    def _event(self):
        return self.db.execute("SELECT * FROM live_events ORDER BY started DESC,rowid DESC LIMIT 1").fetchone()

    def _active(self):
        event = self._event()
        if not event:
            return None, None
        r = self.db.execute("SELECT * FROM live_rounds WHERE event=? ORDER BY ordinal DESC,deadline DESC LIMIT 1", (event["id"],)).fetchone()
        return event, r

    def _new_geography_target(self, code):
        """Prefer unseen recent targets, not just distinct round IDs.

        Persisted round history covers both clue modes and event boundaries.
        Existing codes still reconstruct exactly the same four markers.
        If the remaining nonce space cannot supply a fresh target, select
        the least recently used available target rather than reusing a code.
        """
        recent = self.db.execute(
            "SELECT r.code,r.correct,r.prompt FROM live_rounds r "
            "JOIN live_events e ON e.id=r.event WHERE r.game_key='geography' "
            "ORDER BY e.started DESC,e.rowid DESC,r.ordinal DESC,r.deadline DESC LIMIT ?",
            (GEO_RECENT_ROUNDS,)).fetchall()
        countries,clues = {},{}
        for age,row in enumerate(recent):
            if not 0 <= row['correct'] < 4:
                continue
            old_code=f"{row['code']:04X}"
            marker=markers_for_code(old_code)[row['correct']]
            countries.setdefault(marker.answer.casefold(),age)
            clues.setdefault((row['prompt'] or clue_for(old_code,row['correct'])).casefold(),age)
        used={r[0] for r in self.db.execute(
            "SELECT code FROM live_rounds WHERE code BETWEEN 20480 AND 24575")}
        best=None
        for _ in range(NONCE_SIZE):
            if code not in used:
                short=f'{code:04X}'
                markers=markers_for_code(short)
                ages=[min(countries.get(m.answer.casefold(),GEO_RECENT_ROUNDS),
                          clues.get(clue_for(short,i).casefold(),GEO_RECENT_ROUNDS))
                      for i,m in enumerate(markers)]
                fresh=[i for i,age in enumerate(ages) if age==GEO_RECENT_ROUNDS]
                if fresh:
                    return code,fresh[secrets.randbelow(len(fresh))]
                age=max(ages)
                if best is None or age>best[0]:
                    best=(age,code,[i for i,v in enumerate(ages) if v==age])
            code=next_candidate(code)
        if best is not None:
            _,code,indices=best
            return code,indices[secrets.randbelow(len(indices))]
        raise ValueError("No unused four-character codes remain for this game type; create a fresh isolated event database after archiving the old one")

    def _new_round(self, event, game_key, options=None):
        eid = event["id"]
        prop_state = self._resolve_prop(event)
        if game_key == "dx_checkin":
            index,prompt,choices,correct=-1,'Transmit your station grid. Furthest reception wins.',[], -1
            minutes=event['minutes']
        elif game_key == "geography":
            # Code first: its nibble/nonce reconstructs the four map markers
            # in a receive-only standalone or Ragtime client without RF.
            index, prompt, choices, correct = -1, "", [], -1
            minutes = event["minutes"]
        elif game_key == "trivia":
            seen = {r[0] for r in self.db.execute("SELECT question FROM live_rounds WHERE event=? AND game_key=?", (eid, game_key))}
            index, prompt, choices, correct = trivia_round(seen, prop_state=prop_state)
            minutes = event["minutes"]
        elif game_key in GAMES:
            seen = {r[0] for r in self.db.execute("SELECT question FROM live_rounds WHERE event=? AND game_key=?", (eid, game_key))}
            index, prompt, choices, correct = GAMES[game_key][1](seen)
            minutes = event["minutes"]
        else:
            index, correct = -1, -1
            prompt = "Vote for the next minigame" if game_key == "game_vote" else "Vote for the next band"
            choices = [GAMES[key][0] if game_key == "game_vote" else key for key in options]
            minutes = event["vote_minutes"]
        # Persistent non-reuse: a delayed/replayed old packet must never
        # be accepted for a later round. Search the complete 4096-code type
        # space before failing closed rather than guessing/reusing a code.
        code = new_typed_code(game_key)
        if game_key == "geography":
            code,correct = self._new_geography_target(code)
            prompt = clue_for(f'{code:04X}',correct)
            choices = ['Map location '+letter for letter in 'ABCD']
            index = -1
        else:
            for _ in range(NONCE_SIZE):
                if not self.db.execute("SELECT 1 FROM live_rounds WHERE code=?", (code,)).fetchone():
                    break
                code = next_candidate(code)
            else:
                raise ValueError("No unused four-character codes remain for this game type; create a fresh isolated event database after archiving the old one")
        descriptor=make_descriptor(game_key,f'{code:04X}',question_index=index,
                                   choices=choices,correct=correct,options=options)
        ordinal = self.db.execute("SELECT COALESCE(MAX(ordinal),0)+1 FROM live_rounds WHERE event=?", (eid,)).fetchone()[0]
        deadline = self.clock() + minutes*60
        if event["ends_at"] is not None:
            deadline = min(deadline, event["ends_at"])
        self.db.execute("""INSERT INTO live_rounds
            (code,event,question,choices,correct,deadline,revealed,game_key,prompt,ordinal,options,descriptor,prop_packed)
            VALUES(?,?,?,?,?,?,NULL,?,?,?,?,?,?)""",
            (code,eid,index,json.dumps(choices),correct,deadline,game_key,prompt,ordinal,json.dumps(options) if options else None,descriptor,prop_state.pack_int()))

    def start(self, minutes=None, *, mode="fixed", game="trivia",
              duration_minutes=None, bands=(), vote_minutes=None, reveal_seconds=None,
              preset=None, prop_override=None):
        if prop_override is not None and prop_override not in OVERRIDE_PRESETS:
            raise ValueError(f"Unknown band weather override: {prop_override!r}")
        # Positional `minutes` and optional explicit times still behave as
        # before. Only a caller opting into a preset changes the defaults.
        timing=resolve_timing(preset,round_minutes=minutes,
                              vote_minutes=vote_minutes,reveal_seconds=reveal_seconds)
        minutes=timing['round_minutes']
        vote_minutes=timing['vote_minutes']
        reveal_seconds=timing['reveal_seconds']
        if mode not in MODES or game not in GAMES:
            raise ValueError("Unknown live game or host mode")
        if not 1 <= minutes <= 1440 or not 1 <= vote_minutes <= 1440 or not 1 <= reveal_seconds <= 3600:
            raise ValueError("Invalid round, vote or reveal duration")
        if duration_minutes is not None and not 1 <= duration_minutes <= 10080:
            raise ValueError("Event duration must be 1–10080 minutes")
        bands = list(dict.fromkeys(str(b).strip() for b in bands if str(b).strip()))
        if len(bands) > 4:
            raise ValueError("Choose up to four available bands per ballot")
        with self.lock, self.db:
            event = self._event()
            if event and event["ended"] is None:
                raise ValueError("End the current game before starting another")
            eid = secrets.token_hex(8)
            now = self.clock()
            self.db.execute("""INSERT INTO live_events
                (id,started,ended,minutes,mode,game_key,ends_at,bands,band,vote_minutes,reveal_seconds,timing_preset,prop_override)
                VALUES(?,?,NULL,?,?,?,?,?,?,?,?,?,?)""",
                (eid,now,minutes,mode,game,now+duration_minutes*60 if duration_minutes is not None else None,
                 json.dumps(bands),bands[0] if bands else None,vote_minutes,reveal_seconds,
                 preset or 'custom',prop_override))
            self._new_round(self._event(),game)

    def _counts(self, r):
        counts = [0] * len(json.loads(r["choices"]))
        for a,n in self.db.execute("SELECT answer,COUNT(*) FROM live_entries WHERE code=? GROUP BY answer", (r["code"],)):
            if 0 <= a < len(counts):
                counts[a] = n
        return counts

    def _heard(self,event,call,now):
        self.db.execute("""INSERT INTO live_last_heard VALUES(?,?,?)
            ON CONFLICT(event,callsign) DO UPDATE SET heard=MAX(heard,excluded.heard)""",
            (event,call,now))

    def _recent_teams(self,event):
        """Recent valid Arcade activity, including votes and DX retries.
        Older databases also contribute their recorded entry/reception times.
        """
        now=self.clock()
        rows=self.db.execute("""
            SELECT callsign FROM live_last_heard WHERE event=? AND heard BETWEEN ? AND ?
            UNION
            SELECT x.callsign FROM (
                SELECT callsign,code,received FROM live_entries
                UNION ALL SELECT callsign,code,received FROM live_receptions
                UNION ALL SELECT callsign,code,received FROM live_dx_checkins
                UNION ALL SELECT callsign,code,received FROM live_dx_receptions
            ) x JOIN live_rounds r ON r.code=x.code
            WHERE r.event=? AND x.received BETWEEN ? AND ?
            """,(event,now-TEAM_ACTIVITY_SECONDS,now,event,now-TEAM_ACTIVITY_SECONDS,now))
        return {team_for(row['callsign']) for row in rows} & set(TEAMS)

    def _eligible_games(self,event):
        ready=self._recent_teams(event)==set(TEAMS)
        return [key for key in GAMES if key not in ROTATION_PAUSED and (key not in TEAM_GAMES or ready)]

    def _ballot_winner(self,r,previous,eligible):
        options=json.loads(r['options'])
        counts=self._counts(r)
        available=[i for i,key in enumerate(options) if key in eligible]
        if not available:return None
        high=max(counts[i] for i in available)
        tied=[i for i in available if counts[i]==high]
        if not high:return random.choice(tied)
        return next((i for i in tied if options[i]==previous),tied[0])

    def _automatic_game(self,e):
        game=e['game_key']
        eligible=self._eligible_games(e['id'])
        if game in eligible:return game
        # A team went quiet during the reveal or band vote. Prefer another
        # eligible game from the announced ballot, respecting remaining votes.
        ballot=self.db.execute("""SELECT * FROM live_rounds
            WHERE event=? AND game_key='game_vote' ORDER BY ordinal DESC LIMIT 1""",
            (e['id'],)).fetchone()
        index=self._ballot_winner(ballot,game,eligible) if ballot else None
        game=json.loads(ballot['options'])[index] if index is not None else random.choice(eligible)
        self.db.execute("UPDATE live_events SET game_key=? WHERE id=?",(game,e['id']))
        return game

    def _battle(self,code,*,practice=False):
        return barricade(self.db.execute('SELECT callsign,answer FROM live_entries WHERE code=?',(code,)), practice=practice)

    def _entry_wins(self,r,call,answer):
        return (team_for(call) if r['game_key']=='barricade' else call if r['game_key']=='qrp' else answer) in self._winners(r)

    def _winners(self, r):
        if r["winners"] is not None:
            return json.loads(r["winners"])
        return [r["correct"]] if r["correct"] >= 0 else []

    def reveal(self):
        with self.lock, self.db:
            e,r = self._active()
            if not e or e["ended"] is not None or not r or r["revealed"] is not None:
                return False
            counts = self._counts(r)
            key = r["game_key"]
            if key == 'dx_checkin':
                leaders=self._dx_leaders(r['code'])
                winners=[row['callsign'] for row in leaders[:1]]
            elif key=='barricade':
                winners=self._battle(r['code'])['winners']
            elif key=='qrp':
                leaders=self._qrp_leaders(r['code'])
                winners=[x['callsign'] for x in leaders if x['snr']==leaders[0]['snr']]
            elif key in GAMES:
                winners = GAMES[key][2](r["correct"],counts)
            else:
                options = json.loads(r["options"])
                previous = e["game_key"] if key == "game_vote" else e["band"]
                # A tie retains the current choice if possible; otherwise
                # the displayed ballot order is a deterministic tie break.
                tied = [i for i,n in enumerate(counts) if n == max(counts)]
                if key=="game_vote":
                    winner=self._ballot_winner(r,previous,self._eligible_games(e['id']))
                else:
                    winner=next((i for i in tied if options[i]==previous),tied[0])
                winners=[] if winner is None else [winner]
                column = "game_key" if key == "game_vote" else "band"
                if winner is not None:
                    self.db.execute(f"UPDATE live_events SET {column}=? WHERE id=?", (options[winner],e["id"]))
            self.db.execute("UPDATE live_rounds SET revealed=?,winners=? WHERE code=?", (self.clock(),json.dumps(winners),r["code"]))
            return True

    def end(self):
        with self.lock, self.db:
            e,r = self._active()
            if not e or e["ended"] is not None:
                return False
            self.reveal()
            self.db.execute("UPDATE live_events SET ended=? WHERE id=?", (self.clock(),e["id"]))
            return True

    def next_round(self, game=None, band=None):
        """Manual host advance; never opens a new round over unrevealed answers."""
        with self.lock, self.db:
            e,r = self._active()
            if not e or e["ended"] is not None or not r or r["revealed"] is None:
                return False
            if e["ends_at"] is not None and self.clock() >= e["ends_at"]:
                return self.end()
            if e["mode"] != "manual":
                raise ValueError("Manual advance requires net-controller mode")
            game = game or e["game_key"]
            if game not in GAMES:
                raise ValueError("Unknown minigame")
            if band is not None and band not in json.loads(e["bands"]):
                raise ValueError("Band is not in the configured receiver list")
            self.db.execute("UPDATE live_events SET game_key=?,band=? WHERE id=?", (game,band if band is not None else e["band"],e["id"]))
            self._new_round(self._event(),game)
            return True

    def tick(self):
        with self.lock, self.db:
            e,r = self._active()
            if not e or e["ended"] is not None or not r:
                return False
            now = self.clock()
            if e["ends_at"] is not None and now >= e["ends_at"]:
                return self.end()
            if r["revealed"] is None and now >= r["deadline"]:
                return self.reveal()
            if r["revealed"] is None or now < r["revealed"]+e["reveal_seconds"] or e["mode"] == "manual":
                return False
            key = r["game_key"]
            bands = json.loads(e["bands"])
            if e["mode"] == "party" and key in GAMES:
                games=self._eligible_games(e["id"])
                # Canonical catalog order preserves the existing bitmap descriptor.
                selected=set(random.sample(games,min(4,len(games))))
                self._new_round(e,"game_vote",[key for key in games if key in selected])
            elif e["mode"] == "party" and key == "game_vote" and len(bands)>1:
                self._new_round(e,"band_vote",bands)
            else:
                game=self._automatic_game(e) if e["mode"]=="party" else e["game_key"]
                self._new_round(e,game)
            return True

    def _record_snr(self,code,call,receiver,band,snr):
        try:value=float(snr) if not isinstance(snr,bool) else float('nan')
        except (ValueError,TypeError,OverflowError):return False
        if not math.isfinite(value):return False
        return bool(self.db.execute("""INSERT INTO live_snr_best VALUES(?,?,?,?,?)
            ON CONFLICT(code,callsign,receiver,band) DO UPDATE SET snr=excluded.snr
            WHERE excluded.snr<live_snr_best.snr""",
            (code,call,str(receiver or '').strip()[:100],str(band or '').strip()[:30],value)).rowcount)

    def receive(self,p, *, receiver=None, band=None, receiver_lat=None, receiver_lon=None,
                diagnostic=None, snr=None):
        def report(stage, reason):
            if diagnostic is not None:
                diagnostic(stage, reason)

        if (p.kind!=Kind.LIVE_SUBMISSION or p.game!=TRIVIA or p.destination!="*" or p.sequence or p.revision or p.flags
                or not re.fullmatch(r"[A-Z0-9/-]{1,15}",p.source)):
            report('rejected', 'invalid_app_header')
            return False
        with self.lock,self.db:
            e,r=self._active()
            if not e or not r or e['ended'] is not None:
                report('rejected', 'no_active_event')
                return False
            if r['code']!=p.session:
                report('rejected', 'round_code_mismatch')
                return False
            if r['revealed'] is not None:
                report('rejected', 'round_already_revealed')
                return False
            if self.clock()>=r['deadline']:
                report('rejected', 'round_deadline_expired')
                return False
            if r['game_key']=='dx_checkin':
                try:grid=decode_grid(p.payload)
                except ValueError:
                    report('rejected', 'invalid_dx_grid')
                    return False
                return self._receive_dx(e,r,p.source,grid,receiver,band,receiver_lat,receiver_lon,
                                        report=report,snr=snr)
            if len(p.payload) not in (1,3) or p.payload[0]>=len(json.loads(r['choices'])):
                report('rejected', 'invalid_choice')
                return False
            if r['game_key']=='barricade' and team_for(p.source) is None:
                report('rejected','no_callsign_team');return False
            grid=None
            if len(p.payload)==3:
                try:grid=decode_grid(p.payload[1:])
                except ValueError:
                    report('rejected','invalid_answer_grid');return False
                old=self.db.execute("SELECT grid FROM live_answer_grids WHERE code=? AND callsign=?",
                                    (p.session,p.source)).fetchone()
                if old and old['grid']!=grid:
                    report('rejected','changed_grid_after_submission');return False
            now=self.clock()
            inserted=self.db.execute("INSERT OR IGNORE INTO live_entries VALUES(?,?,?,?)",(p.session,p.source,p.payload[0],now)).rowcount==1
            stored=self.db.execute("SELECT answer FROM live_entries WHERE code=? AND callsign=?", (p.session,p.source)).fetchone()
            if not stored or stored[0]!=p.payload[0]:
                report('rejected', 'changed_answer_after_submission')
                return False
            self._heard(e["id"],p.source,now)
            self._record_snr(p.session,p.source,receiver,band,snr)
            if r["game_key"] not in GAMES:
                report('accepted' if inserted else 'duplicate', 'vote_recorded' if inserted else 'vote_already_recorded')
                return inserted
            if inserted:
                self._achievement(e,r,p.source,"Answer received","New submission",now)
            if grid:
                self.db.execute("INSERT OR IGNORE INTO live_answer_grids VALUES(?,?,?)",
                                (p.session,p.source,grid))
            qrp_added=False
            if r['game_key']=='qrp':
                try:
                    value=float(snr) if not isinstance(snr,bool) else float('nan')
                    if math.isfinite(value):
                        qrp_added=bool(self.db.execute(
                            """INSERT INTO live_qrp_best VALUES(?,?,?,?,?)
                               ON CONFLICT(code,callsign) DO UPDATE SET
                               snr=excluded.snr,receiver=excluded.receiver,band=excluded.band
                               WHERE excluded.snr < live_qrp_best.snr""",
                            (p.session,p.source,value,str(receiver or '')[:100],str(band or '')[:30])).rowcount)
                except (ValueError,TypeError,OverflowError):pass
            position=valid_position(receiver_lat,receiver_lon)
            distance_added=False
            if grid and position is not None and receiver:
                distance_added=bool(self.db.execute(
                    "INSERT OR IGNORE INTO live_answer_distances VALUES(?,?,?,?,?)",
                    (p.session,p.source,str(receiver).strip()[:100],str(band or '').strip()[:30],
                     distance_km(grid,*position))).rowcount)

            receiver=str(receiver or "").strip()[:100]
            band=str(band or "").strip()[:30]
            if not receiver:
                report('accepted' if inserted else 'duplicate', 'answer_recorded' if inserted else 'answer_already_recorded')
                return inserted or qrp_added
            before=self.db.execute("""SELECT DISTINCT x.receiver,x.band FROM live_receptions x
                JOIN live_rounds r ON x.code=r.code WHERE r.event=? AND x.callsign=?""", (e["id"],p.source)).fetchall()
            round_receivers={x[0] for x in self.db.execute("SELECT DISTINCT receiver FROM live_receptions WHERE code=? AND callsign=?", (p.session,p.source))}
            added=self.db.execute("INSERT OR IGNORE INTO live_receptions VALUES(?,?,?,?,?)", (p.session,p.source,receiver,band,now)).rowcount
            if not added:
                report('accepted' if inserted else 'duplicate', 'answer_recorded' if inserted else 'reception_already_recorded')
                return inserted or distance_added or qrp_added
            if receiver not in {x[0] for x in before}:
                self._achievement(e,r,p.source,"New SDR",receiver,now)
            if band and band not in {x[1] for x in before}:
                self._achievement(e,r,p.source,"New band",band,now)
            if round_receivers and receiver not in round_receivers:
                self._achievement(e,r,p.source,f"SDR #{len(round_receivers)+1} this round",receiver,now)
            report('accepted', 'answer_recorded' if inserted else 'new_receiver_reception')
            return True

    def _receive_dx(self,e,r,callsign,grid,receiver,band,lat,lon,*,report=None,snr=None):
        report=report or (lambda *_args: None)
        now=self.clock()
        prior=self.db.execute('SELECT grid FROM live_dx_checkins WHERE code=? AND callsign=?',
                              (r['code'],callsign)).fetchone()
        if prior is not None and prior['grid']!=grid:
            report('rejected', 'changed_grid_after_checkin')
            return False  # Cannot switch claimed location mid-round.
        self._heard(e["id"],callsign,now)
        self._record_snr(r["code"],callsign,receiver,band,snr)
        fresh=self.db.execute('INSERT OR IGNORE INTO live_dx_checkins VALUES(?,?,?,?)',
                              (r['code'],callsign,grid,now)).rowcount==1
        if fresh:self._achievement(e,r,callsign,'Check-in heard','Approximate grid self-reported',now)
        position=valid_position(lat,lon)
        receiver=str(receiver or '').strip()[:100]
        band=str(band or '').strip()[:30]
        # Only receiver-side coordinates can create a DX record.
        if not receiver or position is None:
            report('accepted' if fresh else 'duplicate',
                   'dx_checkin_unscored_missing_receiver_coordinates' if fresh else 'dx_checkin_already_recorded')
            return fresh
        km=distance_km(grid,*position)
        prior=self.db.execute('SELECT receiver,band,distance_km FROM live_dx_receptions WHERE code=? AND callsign=?',
                              (r['code'],callsign)).fetchall()
        best=max((row['distance_km'] for row in prior),default=-1)
        all_time=self.db.execute('SELECT MAX(distance_km) AS best FROM live_dx_receptions WHERE callsign=?',
                                 (callsign,)).fetchone()['best']
        added=self.db.execute('INSERT OR IGNORE INTO live_dx_receptions VALUES(?,?,?,?,?,?,?,?,?)',
                              (r['code'],callsign,receiver,band,grid,position[0],position[1],km,now)).rowcount==1
        if added:
            previous_receivers={row['receiver'] for row in prior}
            if receiver not in previous_receivers:
                self._achievement(e,r,callsign,'New SDR',receiver,now)
                if previous_receivers:
                    self._achievement(e,r,callsign,f'SDR #{len(previous_receivers)+1} this round',receiver,now)
            if band and band not in {row['band'] for row in prior}:
                self._achievement(e,r,callsign,'New band',band,now)
            if km>(all_time if all_time is not None else -1):
                self._achievement(e,r,callsign,'Personal DX record',f'{km:,.0f} km via {receiver}',now)
            elif km>best:
                self._achievement(e,r,callsign,'Round DX record',f'{km:,.0f} km via {receiver}',now)
            report('accepted', 'dx_checkin_scored' if fresh else 'dx_new_receiver_scored')
            return True
        report('accepted' if fresh else 'duplicate', 'dx_checkin_scored' if fresh else 'dx_reception_already_recorded')
        return fresh

    def _dx_leaders(self,code):
        rows=self.db.execute("""SELECT x.callsign,x.grid,x.receiver,x.band,
                                 x.receiver_lat,x.receiver_lon,x.distance_km AS km
                                 FROM live_dx_receptions x
                                 WHERE x.code=? AND x.distance_km=(
                                     SELECT MAX(y.distance_km) FROM live_dx_receptions y
                                     WHERE y.code=x.code AND y.callsign=x.callsign)
                                 ORDER BY km DESC,x.callsign,x.receiver""",(code,)).fetchall()
        seen=set();results=[]
        for item in rows:
            if item['callsign'] in seen:continue
            seen.add(item['callsign'])
            row=dict(item);row['points']=dx_points(row['km'])
            results.append(row)
        return results

    def _achievement(self,e,r,call,title,detail,now):
        self.db.execute("INSERT INTO live_achievements(event,code,callsign,title,detail,created) VALUES(?,?,?,?,?,?)",
                        (e["id"],r["code"],call,title,detail,now))

    def _qrp_leaders(self,code):
        return [dict(x) for x in self.db.execute(
            "SELECT callsign,snr,receiver,band FROM live_qrp_best WHERE code=? ORDER BY snr,callsign",(code,))]

    def _best_answer_km(self,code,call):
        return self.db.execute("SELECT MAX(km) FROM live_answer_distances WHERE code=? AND callsign=?",
                               (code,call)).fetchone()[0]

    def _answer_points(self,code,call):
        return round(POINTS*multiplier(self._best_answer_km(code,call)))

    def _profiles(self):
        profiles={}
        def stats(call):
            return profiles.setdefault(call,dict(rounds=0,receivers=0,best_km=0.,trivia=0,geography=0,team_wins=0))
        for row in self.db.execute("""
            SELECT callsign,COUNT(DISTINCT code) AS n FROM (
              SELECT a.callsign,a.code FROM live_entries a JOIN live_rounds r ON r.code=a.code
              WHERE r.game_key NOT IN ('game_vote','band_vote')
              UNION SELECT callsign,code FROM live_dx_checkins
            ) GROUP BY callsign"""):
            stats(row['callsign'])['rounds']=row['n']
        for row in self.db.execute("""
            SELECT callsign,COUNT(DISTINCT receiver) AS n FROM (
              SELECT callsign,receiver FROM live_receptions
              UNION SELECT callsign,receiver FROM live_dx_receptions
            ) GROUP BY callsign"""):
            stats(row['callsign'])['receivers']=row['n']
        for row in self.db.execute("""
            SELECT callsign,MAX(km) AS km FROM (
              SELECT callsign,km FROM live_answer_distances
              UNION ALL SELECT callsign,distance_km AS km FROM live_dx_receptions
            ) GROUP BY callsign"""):
            stats(row['callsign'])['best_km']=row['km']
        for row in self.db.execute("""
            SELECT a.callsign,a.answer,r.game_key,r.correct,r.winners FROM live_entries a
            JOIN live_rounds r ON a.code=r.code
            WHERE r.revealed IS NOT NULL AND r.game_key IN ('trivia','geography')"""):
            if row['answer'] in self._winners(row):
                stats(row['callsign'])[row['game_key']]+=1
        for row in self.db.execute("""
            SELECT a.callsign,a.answer,r.game_key,r.correct,r.winners FROM live_entries a
            JOIN live_rounds r ON a.code=r.code WHERE r.revealed IS NOT NULL AND r.game_key='barricade'"""):
            if self._entry_wins(row,row['callsign'],row['answer']):stats(row['callsign'])['team_wins']+=1
        return {c:dict(**v,team=team_for(c),badges=earned_badges(v)) for c,v in profiles.items()}

    def _geo_high_flux_bonus(self, r, call: str, prop: PropagationState) -> int:
        if prop.code != "HIGH_FLUX":
            return 0
        km = self._best_answer_km(r["code"], call)
        if km is not None and km >= 5000:
            return 25
        winners = self._winners(r)
        if winners:
            code_hex = f'{r["code"]:04X}'
            marker = markers_for_code(code_hex)[winners[0]]
            if is_near_grey_line(marker.lat, marker.lon, r["deadline"]):
                return 25
        return 0

    def _compute_streaks_and_rounds(self, event=None):
        """Evaluate revealed non-voting rounds chronologically for streaks & scoring breakdowns."""
        sql = """SELECT r.* FROM live_rounds r
            JOIN live_events e ON e.id=r.event
            WHERE r.revealed IS NOT NULL AND r.game_key NOT IN ('game_vote','band_vote')"""
        args = []
        if event:
            sql += " AND r.event=?"
            args.append(event)
        sql += " ORDER BY e.rowid, r.ordinal, r.deadline"
        totals: dict[str, int] = {}
        streaks_by_event: dict[str, dict[str, PlayerStreak]] = {}
        round_breakdowns: dict[int, dict[str, dict]] = {}
        for r in self.db.execute(sql, args):
            eid = r["event"]
            est = streaks_by_event.setdefault(eid, {})
            prop = self._round_prop(r)
            prop_mult = prop.multiplier
            key = r["game_key"]
            breakdowns: dict[str, dict] = {}
            round_participants: set[str] = set()
            if key == "dx_checkin":
                leaders = self._dx_leaders(r["code"])
                dx_points_map = {x["callsign"]: x["points"] for x in leaders}
                checkins = [x["callsign"] for x in self.db.execute("SELECT callsign FROM live_dx_checkins WHERE code=?", (r["code"],))]
                for call in checkins:
                    round_participants.add(call)
                    st = est.setdefault(call, PlayerStreak())
                    if call in dx_points_map:
                        st.record(True)
                        bd = compute_round_points(dx_points_map[call], st, prop_mult)
                    else:
                        st.record(False)
                        bd = compute_round_points(0, st, prop_mult)
                    bd["sfi"] = prop.sfi
                    bd["kp"] = prop.kp
                    breakdowns[call] = bd
                    if bd["total"] > 0:
                        totals[call] = totals.get(call, 0) + bd["total"]
            else:
                rows = self.db.execute("SELECT callsign,answer FROM live_entries WHERE code=?", (r["code"],)).fetchall()
                for row in rows:
                    call = row["callsign"]
                    round_participants.add(call)
                    st = est.setdefault(call, PlayerStreak())
                    won = self._entry_wins(r, call, row["answer"])
                    if won:
                        st.record(True)
                        base = self._answer_points(r["code"], call)
                        if key == "geography":
                            base += self._geo_high_flux_bonus(r, call, prop)
                        bd = compute_round_points(base, st, prop_mult)
                    else:
                        st.record(False)
                        bd = compute_round_points(0, st, prop_mult)
                    bd["sfi"] = prop.sfi
                    bd["kp"] = prop.kp
                    breakdowns[call] = bd
                    if bd["total"] > 0:
                        totals[call] = totals.get(call, 0) + bd["total"]
            # Reset streak for any previously active player in this event who missed the round
            for call, st in est.items():
                if call not in round_participants:
                    st.record(False)
            round_breakdowns[r["code"]] = breakdowns
        return totals, streaks_by_event, round_breakdowns

    def _scores(self,event=None):
        totals, _, _ = self._compute_streaks_and_rounds(event)
        return [dict(callsign=c,points=n) for c,n in sorted(totals.items(),key=lambda x:(-x[1],x[0]))[:100]]

    def _last_revealed_result(self, event_id):
        """Last completed *game* answer for the stream, not intermission votes.

        Never read the unrevealed correct index, or leave a stale answer from
        a previous event on a newly started tournament.
        """
        if not event_id:
            return None
        r=self.db.execute("""SELECT * FROM live_rounds
            WHERE event=? AND revealed IS NOT NULL
              AND game_key NOT IN ('game_vote','band_vote')
            ORDER BY ordinal DESC,deadline DESC LIMIT 1""",(event_id,)).fetchone()
        if r is None:
            return None
        key=r['game_key']
        if key not in GAMES:
            return None
        choices=json.loads(r['choices'])
        winners=self._winners(r)
        code=f'{r["code"]:04X}' if r['code']<=0xFFFF else f'{r["code"]:08X}'
        question=r['prompt'] or (QUESTIONS[r['question']][0] if 0<=r['question']<len(QUESTIONS) else '')
        if key=='dx_checkin':
            leaders=self._dx_leaders(r['code'])
            answer=(f"{leaders[0]['callsign']} · {leaders[0]['km']:,.0f} km via {leaders[0]['receiver']}"
                    if leaders else 'No scored check-ins this round')
        elif key=='qrp':
            leaders=self._qrp_leaders(r['code'])
            answer=(', '.join(winners)+f" · {leaders[0]['snr']:+.1f} dB" if winners else 'No measured SNR this round')
        elif key=='barricade':
            battle=self._battle(r['code'],practice=True)
            practice=battle.get('practice')
            if practice:
                crew=practice['crew']
                verdict='breached the training fort' if practice['breached'] else 'held off by the training fort'
                answer=f'{crew} {verdict} · Co-op'
            elif winners:
                answer=winners[0]+' wins the battle!'
            else:
                answer='Draw' if any(map(sum,battle['teams'].values())) else 'No stations joined the battle'
        elif key=='geography' and winners:
            index=winners[0]
            answer=f'{chr(65+index)} · {markers_for_code(code)[index].answer}'
        elif winners:
            labels=[f'{chr(65+i)} · {choices[i]}' for i in winners if 0<=i<len(choices)]
            answer=' / '.join(labels) if labels else 'No winning answer'
        elif key=='minority':
            answer='No minority winner (tie or too few choices)'
        else:
            answer='No winning answer'
        # Derive per-round awards from the same scoring rules as the cumulative leaderboard.
        _, _, round_breakdowns = self._compute_streaks_and_rounds(event_id)
        breakdowns = round_breakdowns.get(r['code'], {})
        prop = self._round_prop(r)
        if key=='dx_checkin':
            rows=self.db.execute('SELECT callsign FROM live_dx_checkins WHERE code=?',(r['code'],))
        else:
            rows=self.db.execute('SELECT callsign,answer FROM live_entries WHERE code=?',(r['code'],))
        awards=[]
        breakdown={}
        for x in rows:
            call = x['callsign']
            bd = breakdowns.get(call) or compute_round_points(0, 0, prop.multiplier)
            awards.append(dict(callsign=call, points=bd['total']))
            breakdown[call] = bd
        awards.sort(key=lambda x:(-x['points'],x['callsign']))
        return dict(code=code,game_key=key,title=GAMES[key][0],question=question,
                    answer=answer,revealed_at=r['revealed'],awards=awards,
                    breakdown=breakdown,prop=prop.to_dict())

    def _recent_event(self):
        """Public scoreboard from the most recently *completed* event only."""
        e=self.db.execute("SELECT id,started,ended,mode,game_key FROM live_events "
                          "WHERE ended IS NOT NULL ORDER BY ended DESC,rowid DESC LIMIT 1").fetchone()
        if not e:return None
        scores=self._scores(e['id'])
        games=self.db.execute("SELECT COUNT(*) FROM live_rounds WHERE event=? "
            "AND revealed IS NOT NULL AND game_key NOT IN ('game_vote','band_vote')",
            (e['id'],)).fetchone()[0]
        return dict(started=e['started'],ended=e['ended'],mode=e['mode'],
                    rounds=games,leaders=scores[:5],
                    last_result=self._last_revealed_result(e['id']))

    def _public_records(self,event=None):
        """Historical reception records; no grids, answers, or raw RF metadata."""
        scope=" AND r.event=?" if event is not None else ""
        args=(event,) if event is not None else ()
        def top(source,metric,aggregate,order,*,extra="",include_votes=False):
            game_filter="1=1" if include_votes else "r.game_key NOT IN ('game_vote','band_vote')"
            sql=f"""SELECT x.callsign,{aggregate}({metric}) AS value FROM ({source}) x
                JOIN live_rounds r ON x.code=r.code
                WHERE {game_filter}{scope}{extra}
                GROUP BY x.callsign ORDER BY value {order},x.callsign LIMIT 10"""
            return [dict(row) for row in self.db.execute(sql,args)]
        participation="""SELECT code,callsign FROM live_entries
            UNION SELECT code,callsign FROM live_dx_checkins"""
        distance="""SELECT code,callsign,km FROM live_answer_distances
            UNION ALL SELECT code,callsign,distance_km AS km FROM live_dx_receptions"""
        receivers="""SELECT code,callsign,receiver FROM live_receptions
            UNION ALL SELECT code,callsign,receiver FROM live_dx_receptions"""
        totals=dict(self.db.execute(f"""SELECT COUNT(*) AS checkins,
            COUNT(DISTINCT x.callsign) AS stations FROM ({participation}) x
            JOIN live_rounds r ON x.code=r.code
            WHERE r.game_key NOT IN ('game_vote','band_vote'){scope}""",args).fetchone())
        totals['rounds']=self.db.execute(f"""SELECT COUNT(*) FROM live_rounds r
            WHERE r.revealed IS NOT NULL AND r.game_key NOT IN ('game_vote','band_vote'){scope}""",args).fetchone()[0]
        return dict(totals=totals,
            longest_distance=top(distance,"x.km","MAX","DESC"),
            lowest_snr=top("SELECT code,callsign,snr FROM live_snr_best UNION ALL SELECT code,callsign,snr FROM live_qrp_best","x.snr","MIN","ASC",include_votes=True),
            most_checkins=top(participation,"DISTINCT x.code","COUNT","DESC"),
            most_receivers=top(receivers,"DISTINCT x.receiver","COUNT","DESC",extra=" AND x.receiver<>''"))

    def _relay_sky(self, event, code, round_entries):
        # Accepted entries are append-only within a round. Avoid replaying
        # the event history on each broadcast frame.
        key = (event, code, round_entries)
        if getattr(self, '_sky_key', None) != key:
            rows = self.db.execute("""
                SELECT callsign FROM (
                    SELECT r.ordinal, a.received, a.callsign, a.rowid AS sequence
                    FROM live_rounds r JOIN live_entries a USING(code) WHERE r.event=?
                    UNION ALL
                    SELECT r.ordinal, a.received, a.callsign, a.rowid AS sequence
                    FROM live_rounds r JOIN live_dx_checkins a USING(code) WHERE r.event=?
                ) ORDER BY ordinal, received, sequence
            """, (event, event))
            calls = []
            medals = {}
            crew = set()
            chart = 0
            for row in rows:
                call = row[0]
                if call in crew:
                    continue
                crew.add(call)
                calls.append(call)
                _, stars, _ = SKY_SHAPES[chart % len(SKY_SHAPES)]
                if len(crew) == len(stars):
                    for member in crew:
                        medals[member] = medals.get(member, 0) + 1
                    crew.clear()
                    chart += 1
            leaders = sorted(medals.items(), key=lambda row: (-row[1], row[0]))
            self._sky_snapshot = dict(event=event, total=len(calls), recent=calls[-10:], medals=leaders)
            self._sky_key = key
        return self._sky_snapshot

    def snapshot(self, *, include_records=False):
        with self.lock:
            e,r = self._active()
            prop = self._round_prop(r) if r else (self._resolve_prop(e) if e else PropagationState())
            _, streaks_by_event, _ = self._compute_streaks_and_rounds(e["id"]) if e else ({}, {}, {})
            event_streaks = {c: st.to_dict() for c, st in streaks_by_event.get(e["id"], {}).items()} if e else {}
            result = dict(active=bool(e and e["ended"] is None),round=None,
                          recent_event=self._recent_event(),profiles=self._profiles(),
                          all_time=self._scores(),game=self._scores(e["id"]) if e else [],
                          mode=e["mode"] if e else None,band=e["band"] if e else None,
                          bands=json.loads(e["bands"]) if e else [],ends_at=e["ends_at"] if e else None,
                          prop=prop.to_dict(),streaks=event_streaks,
                          last_result=self._last_revealed_result(e['id']) if e else None,
                          timing=(dict(preset=e['timing_preset'],round_minutes=e['minutes'],
                                       vote_minutes=e['vote_minutes'],reveal_seconds=e['reveal_seconds']) if e else None),
                          achievements=[dict(x) for x in self.db.execute(
                            "SELECT id,callsign,title,detail,created FROM live_achievements WHERE event=? ORDER BY id DESC LIMIT 20",
                            (e["id"],))][::-1] if e else [])
            if include_records:
                result['records']={'all_time':self._public_records(),
                    'event':self._public_records(e['id']) if e else None}
            if r:
                revealed = r["revealed"] is not None
                key = r["game_key"]
                voting = key not in GAMES
                winners = self._winners(r) if revealed else []
                if key == 'dx_checkin':
                    entries=[dict(callsign=x['callsign'],received=True)
                             for x in self.db.execute('SELECT callsign FROM live_dx_checkins WHERE code=? ORDER BY received,callsign',(r['code'],))]
                else:
                    entries = [dict(callsign=x["callsign"],**({"move":ACTIONS[x["answer"]]} if key=="barricade" else {}),**({"correct":self._entry_wins(r,x["callsign"],x["answer"])} if revealed and not voting else {}))
                               for x in self.db.execute("SELECT * FROM live_entries WHERE code=? ORDER BY received,callsign",(r["code"],))]
                result['relay_sky']=self._relay_sky(e['id'],r['code'],len(entries))
                qrp={x['callsign']:x for x in self._qrp_leaders(r['code'])} if key=='qrp' else {}
                for entry in entries:
                    call=entry['callsign']
                    if call in qrp:entry['snr']=qrp[call]['snr']
                    if key=='dx_checkin':
                        km=next((x['km'] for x in self._dx_leaders(r['code']) if x['callsign']==call),None)
                    else:km=self._best_answer_km(r['code'],call)
                    if km is not None:
                        entry['km']=km
                        if key!='dx_checkin' and not voting:entry['multiplier']=multiplier(km)
                phase = "ended" if not result["active"] else "voting" if voting and not revealed else "accepting" if not revealed else "manual" if e["mode"]=="manual" else "reveal"
                transition = None
                if phase in ("voting","accepting"):
                    transition = r["deadline"]
                elif phase == "reveal":
                    transition = r["revealed"] + e["reveal_seconds"]
                if result["active"] and e["ends_at"] is not None:
                    transition = min(transition,e["ends_at"]) if transition is not None else e["ends_at"]
                result.update(phase=phase,transition_at=transition)
                if voting:
                    counts = self._counts(r)
                    result["ballot"] = dict(counts=counts,total=sum(counts),
                        leaders=[i for i,n in enumerate(counts) if n==max(counts) and n>0])
                result["round"] = dict(code=f'{r["code"]:04X}',
                    extended_code=format_extended(f'{r["code"]:04X}',r['descriptor']),question=('Transmit your station grid. Furthest reception wins.' if key=='dx_checkin' else r["prompt"] or QUESTIONS[r["question"]][0]),
                    choices=json.loads(r["choices"]),deadline=r["deadline"],revealed=revealed,entries=entries,
                    game_key=key,title=GAMES[key][0] if key in GAMES else "Intermission",voting=voting,
                    **({'qrp':{'leaders':list(qrp.values()),'checked_in':len(entries),'measured':len(qrp)}} if key=='qrp' else {}),
                    **({'battle':self._battle(r['code'],practice=revealed)} if key=='barricade' else {}),
                    **({'dx':dict(leaders=self._dx_leaders(r['code']),
                                  checked_in=len(entries),
                                  located=len(self._dx_leaders(r['code'])),
                                  self_reported=True,
                                  sfi=prop.sfi,
                                  kp=prop.kp)} if key=='dx_checkin' else {}),
                    **({"geo":dict(mode=mode_for_code(f'{r["code"]:04X}'),
                                   markers=map_points(f'{r["code"]:04X}'),
                                   show_grey_line=prop.code=='HIGH_FLUX',
                                   **({"answer":winners[0],"country":markers_for_code(f'{r["code"]:04X}')[winners[0]].answer} if revealed and len(winners)==1 else {}))} if key == 'geography' else {}),
                    **({"winners":winners,"correct":winners[0] if len(winners)==1 and key not in ('dx_checkin','barricade','qrp') else -1,"counts":self._counts(r)} if revealed else {}))
            return result

    def close(self):
        with self.lock:
            self.db.close()
