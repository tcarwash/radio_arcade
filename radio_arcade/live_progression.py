"""Shared progression rules. No network lookups or additional transmissions."""
from __future__ import annotations
from dataclasses import dataclass
import math
import re

DISTANCE_TIERS=((0,1.),(100,1.),(500,1.02),(1000,1.05),(2500,1.12),(5000,1.20),(10000,1.35))
ACTIONS=('Build','Attack','Repair','Scout')
ACTION_HELP=('Reinforce your wall (+30)','Damage enemy wall (−65)','Restore your wall (+20)','Boost allied attack (up to +80%)')
BARRICADE_PROMPT='Protect your wall. Damage theirs. Highest integrity wins.'
BADGE_REQUIREMENTS={
    'first-contact':'Participate in your first round',
    'signal-hunter':'Heard by 10 distinct SDRs',
    'long-haul':'Received at least 5,000 km away',
    'elmer':'50 correct trivia answers',
    'cartographer':'50 correct geography answers',
    'veteran':'Participate in 500 distinct rounds',
    'defender':'Win 10 team rounds',
}

def badge_guide():
    return [dict(id=k,emoji=emoji,title=title,requirement=BADGE_REQUIREMENTS[k])
            for k,emoji,title,_,_ in BADGES]

TEAMS=('Cyan','Amber')
BADGES=(
    ('first-contact','🌱','First Contact',1,'rounds'),
    ('signal-hunter','📡','Signal Hunter',10,'receivers'),
    ('long-haul','🛰️','Long Haul',5000,'best_km'),
    ('elmer','🧠','Elmer',50,'trivia'),
    ('cartographer','🧭','Cartographer',50,'geography'),
    ('veteran','💎','Arcade Veteran',500,'rounds'),
    ('defender','🛡️','Defender',10,'team_wins'),
)

def multiplier(km):
    if km is None or not math.isfinite(km) or km<0:return 1.
    for (lo,a),(hi,b) in zip(DISTANCE_TIERS,DISTANCE_TIERS[1:]):
        if km<=hi:return a+(b-a)*(km-lo)/(hi-lo)
    return 2.5

def team_for(callsign):
    """Prefer a full callsign component over portable prefixes/suffixes."""
    call=str(callsign).upper().split('-')[0]
    parts=call.split('/')
    candidates=[p for p in parts if re.fullmatch(r'[A-Z0-9]+[0-9][A-Z]+',p)]
    base=max(candidates,key=len) if candidates else parts[0]
    digits=re.findall(r'\d',base)
    return TEAMS[int(digits[-1])%2] if digits else None

def barricade(actions, *, practice=False):
    """One action per station, normalized by team size. Both sides must play."""
    counts={t:[0]*4 for t in TEAMS}
    for call,action in actions:
        t=team_for(call)
        if t and 0<=action<4:counts[t][action]+=1
    present = [side for side in TEAMS if sum(counts[side])]
    if practice and len(present) == 1:
        crew = present[0]
        opponent = next(side for side in TEAMS if side != crew)
        defense = dict(counts, **{opponent: [1, 0, 0, 0]})
        health = _barricade_health(defense)
        return dict(winners=[], teams=counts, health=health, practice=dict(
            crew=crew, opponent=opponent, breached=health[crew] > health[opponent]))
    if len(present) < 2:
        return dict(winners=[],teams=counts,health={t:100 for t in TEAMS})
    health = _barricade_health(counts)
    best = max(health.values())
    winners = [side for side in TEAMS if health[side] == best]
    return dict(winners=winners if len(winners)==1 else [],teams=counts,health=health)


def _barricade_health(counts):
    def ratios(t):
        return [n/sum(counts[t]) for n in counts[t]]
    health={}
    for team,other in (TEAMS,TEAMS[::-1]):
        build,attack,repair,scout=ratios(team)
        _,incoming,_,enemy_scout=ratios(other)
        health[team]=round(max(0,min(140,100+30*build+20*repair-65*incoming*(1+.8*enemy_scout))),3)
    return health

def earned_badges(stats):
    return [dict(id=k,emoji=emoji,title=title) for k,emoji,title,n,field in BADGES
            if stats.get(field,0)>=n]


def streak_multiplier(streak: int) -> float:
    """Consecutive-round streak multiplier: 1.0x for 0-1, +0.1x per round up to 2.0x."""
    n = max(0, int(streak))
    if n <= 1:
        return 1.0
    return round(min(2.0, 1.0 + 0.1 * (n - 1)), 2)


@dataclass
class PlayerStreak:
    """Track consecutive valid/correct round submissions for a player."""

    current_streak: int = 0
    best_streak: int = 0

    def record(self, correct: bool) -> int:
        if correct:
            self.current_streak += 1
            if self.current_streak > self.best_streak:
                self.best_streak = self.current_streak
        else:
            self.current_streak = 0
        return self.current_streak

    def multiplier(self) -> float:
        return streak_multiplier(self.current_streak)

    def badge_text(self) -> str | None:
        if self.current_streak < 2:
            return None
        return f"STREAK {self.current_streak} ({self.multiplier():.1f}x)"

    def to_dict(self) -> dict:
        return {
            "current_streak": self.current_streak,
            "best_streak": self.best_streak,
            "multiplier": self.multiplier(),
            "badge_text": self.badge_text(),
        }


def compute_round_points(
    base_points: float,
    streak: int | PlayerStreak = 0,
    prop_mult: float = 1.0,
) -> dict:
    """Combine base points, streak multiplier, and propagation multiplier."""
    streak_val = streak.current_streak if isinstance(streak, PlayerStreak) else max(0, int(streak))
    s_mult = streak.multiplier() if isinstance(streak, PlayerStreak) else streak_multiplier(streak_val)
    p_mult = float(prop_mult)
    total = round(float(base_points) * s_mult * p_mult)
    return {
        "base": round(float(base_points)),
        "streak": streak_val,
        "streak_mult": s_mult,
        "prop_mult": p_mult,
        "total": total,
    }


# Each shape defines its star positions and the connections that light up.
SKY_SHAPES = (
    ('Beacon', ((100,105),(260,49),(420,105)), ((0,1),(1,2),(2,0))),
    ('Kite', ((255,38),(365,75),(255,102),(145,75),(410,132)),
     ((0,1),(1,2),(2,3),(3,0),(2,4))),
    ('Big Dipper', ((40,51),(113,43),(190,55),(267,76),(365,59),(443,108),(310,120)),
     ((0,1),(1,2),(2,3),(3,4),(4,5),(5,6),(6,3))),
    ('Lightning', ((125,41),(327,41),(235,79),(405,122)), ((0,1),(1,2),(2,3))),
    ('Hourglass', ((92,44),(414,44),(252,83),(92,122),(414,122),(252,122)),
     ((0,1),(0,2),(1,2),(2,3),(2,4),(3,5),(5,4))),
)
