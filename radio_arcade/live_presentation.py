"""Shared display-only clock and vote animation; never advances the game."""
import math
import time

def countdown(data, now=None):
    now = time.time() if now is None else now
    phase = data.get("phase")
    deadline = data.get("transition_at")
    label = {"voting":"VOTE CLOSES", "accepting":"ANSWERS CLOSE",
             "reveal":"NEXT STAGE", "manual":"NET CONTROLLER", "ended":"EVENT COMPLETE"}.get(phase,"READY")
    if deadline is None:
        return label, "WAITING" if phase == "manual" else "—"
    seconds = max(0,math.ceil(deadline-now))
    if data.get("ends_at") == deadline:
        label = "EVENT ENDS"
    return label, f"{seconds//3600:02d}:{seconds//60%60:02d}:{seconds%60:02d}" if seconds>=3600 else f"{seconds//60:02d}:{seconds%60:02d}"

class VoteMotion:
    """Interpolate bars and highlight additions, including equal-share votes."""
    def __init__(self,clock=time.monotonic):
        self.clock=clock
        self.code=None
        self.counts=[]
        self.start=[]
        self.target=[]
        self.changed=set()
        self.at=0
    def update(self,data):
        code=(data.get("round") or {}).get("code")
        counts=(data.get("ballot") or {}).get("counts",[])
        total=sum(counts)
        target=[n/total if total else 0 for n in counts]
        if code!=self.code:
            self.code=code
            self.counts=list(counts)
            self.start=self.target=target
            self.changed=set()
        elif counts!=self.counts:
            self.start=self.values()
            self.target=target
            self.changed={i for i,n in enumerate(counts) if n>self.counts[i]}
            self.counts=list(counts)
            self.at=self.clock()
    def values(self):
        t=min(1,max(0,(self.clock()-self.at)/.65))
        t=1-(1-t)**3
        return [a+(b-a)*t for a,b in zip(self.start,self.target)]
    def pulse(self,i):
        return i in self.changed and self.clock()-self.at<1.5
    def animating(self):
        return bool(self.changed) and self.clock()-self.at<1.5

class AchievementFeed:
    """Queue new event notices; suppress replay of historical notices on open."""
    def __init__(self,clock=time.monotonic):
        self.clock=clock
        self.last=None
        self.queue=[]
        self.current=None
        self.until=0
    def update(self,data):
        events=data.get("achievements",[])
        if self.last is None:
            self.last=max((x["id"] for x in events),default=0)
        else:
            new=[x for x in events if x["id"]>self.last]
            if new:
                self.last=max(x["id"] for x in new)
                self.queue.extend(new)
                self.queue=self.queue[-20:]
        if self.clock()>=self.until:
            self.current=self.queue.pop(0) if self.queue else None
            self.until=self.clock()+3 if self.current else 0
        return self.current
    def emphasis(self):
        # Short entrance emphasis followed by a steady, readable notice.
        return max(0,min(1,(self.until-self.clock()-2.55)/.45)) if self.current else 0


class ReceptionCelebration:
    """One celebration per unique participant per round, independent of achievements."""
    def __init__(self, clock=time.monotonic):
        from collections import deque
        self.clock=clock
        self.code=None
        self.seen=set()
        self.queue=deque()
        self.current=None
        self.until=0
        self.initial=True

    def update(self,data):
        r=data.get('round') or {}
        code=r.get('code')
        entries={x["callsign"]:x for x in r.get("entries",[]) if x.get("callsign")}
        calls=list(entries)
        if code!=self.code:
            self.code=code
            self.seen=set()
        if self.initial:
            self.seen.update(calls)
            self.initial=False
        elif code and data.get('active'):
            for call in calls:
                if call not in self.seen:
                    item=(call, 'CHECK-IN RECEIVED' if r.get('dx') else 'VOTE RECEIVED' if r.get('voting') else 'ANSWER RECEIVED', code)
                    entry=entries[call]
                    if entry.get('km') is not None:
                        item+=({'km':entry['km'],'multiplier':entry.get('multiplier')},)
                    self.queue.append(item)
                    self.seen.add(call)
        if self.clock()>=self.until:
            self.current=self.queue.popleft() if self.queue else None
            self.until=self.clock()+4.5 if self.current else 0
        return self.current


class RevealCelebration:
    """Display each newly revealed game result once, with paginated awards."""
    def __init__(self,clock=time.monotonic):
        self.clock=clock
        self.initial=True
        self.key=None
        self.current=None
        self.started=0
        self.until=0

    def update(self,data):
        result=data.get('last_result')
        key=(result.get('code'),result.get('revealed_at')) if result else None
        if self.initial:
            self.initial=False
            self.key=key
        elif key!=self.key:
            self.key=key
            self.current=result
            self.started=self.clock()
            pages=max(1,math.ceil(len(result.get('awards',[]))/8)) if result else 1
            self.until=self.started+max(8,pages*4)
        if self.clock()>=self.until:self.current=None
        return self.current

    def page(self):
        awards=(self.current or {}).get('awards',[])
        pages=max(1,math.ceil(len(awards)/8))
        index=min(pages-1,int(max(0,self.clock()-self.started)/4))
        return awards[index*8:(index+1)*8],index+1,pages


def weather_pill_model(data):
    """Return normalized Band Weather Pill metadata from a snapshot or cue."""
    prop = (data or {}).get('prop')
    if not isinstance(prop, dict):
        return None
    return {
        'text': prop.get('pill_text') or f"SFI {prop.get('sfi', 100)} · Kp {prop.get('kp', 2)} · {prop.get('label', 'NORMAL 1x')}",
        'theme': prop.get('theme', 'normal'),
        'modifier': prop.get('modifier', 'NORMAL'),
        'multiplier': prop.get('multiplier', 1.0),
        'simulated': bool(prop.get('simulated', False)),
    }


def streak_badge_model(data, callsign=None):
    """Return Streak Badge metadata when current_streak >= 2, else None."""
    streaks = (data or {}).get('streaks') or {}
    call = str(callsign or '').strip().upper()
    info = streaks.get(call) if call else None
    if not isinstance(info, dict):
        return None
    count = int(info.get('current_streak', 0) or 0)
    if count < 2:
        return None
    mult = float(info.get('multiplier', 1.0) or 1.0)
    return {
        'current_streak': count,
        'best_streak': int(info.get('best_streak', count) or count),
        'multiplier': mult,
        'text': info.get('badge_text') or f"STREAK {count} ({mult:.1f}x)",
    }
