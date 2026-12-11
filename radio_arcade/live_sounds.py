"""Short original arcade cues, routed only to an explicitly selected effects sink."""
import math
import struct
from PySide6.QtCore import QObject,QProcess,QProcessEnvironment

SINK='broadcast_fx'
SERVER='unix:/run/radio/pulse/native'
RATE=48000
NOTES={
    'received':((659,.065),(880,.095)),
    'round':((440,.09),(554,.09),(659,.13)),
    'reveal':((523,.1),(659,.1),(784,.1),(1047,.22)),
    'storm':((880,.14),(440,.20)),
    'flare':((1000,.08),(0,.04),(1000,.08),(0,.04),(1000,.08)),
    'flux':((523,.10),(659,.10),(784,.16)),
    'streak_3':((523,.07),(659,.07),(784,.10)),
    'streak_5':((587,.07),(740,.07),(880,.11)),
    'streak_10':((659,.07),(831,.07),(988,.10),(1319,.15)),
}

def pcm(name):
    result=bytearray()
    for frequency,seconds in NOTES[name]:
        count=round(RATE*seconds)
        if frequency<=0:
            result.extend(b'\x00\x00'*count)
            continue
        for i in range(count):
            t=i/RATE
            envelope=min(1,t/.006,(count-i)/RATE/.035)
            sample=(math.sin(2*math.pi*frequency*t)+.18*math.sin(4*math.pi*frequency*t))/1.18
            result.extend(struct.pack('<h',round(32767*.18*envelope*sample)))
    return bytes(result)

class CueEvents:
    """No replay on startup or repeated sounds from painting the same snapshot."""
    def __init__(self):
        self.key=None
        self.seen=set()
        self.initial=True
        self.revealed=False
        self.prop_theme=None
        self.streaks={}

    def update(self,data):
        r=data.get('round') or {}
        key=r.get('code') if data.get('active') else None
        calls={x['callsign'] for x in r.get('entries',[]) if x.get('callsign')}
        revealed=bool(r.get('revealed'))
        prop_theme=(data.get('prop') or {}).get('theme')
        streaks={c:int(v.get('current_streak',0) or 0) for c,v in (data.get('streaks') or {}).items() if isinstance(v,dict)}
        event=None
        if not self.initial:
            if prop_theme and self.prop_theme and prop_theme!=self.prop_theme and prop_theme in ('storm','flare','flux'):
                event=prop_theme
            if event is None:
                for call,cur in streaks.items():
                    if cur>self.streaks.get(call,0) and cur in (3,5,10):
                        event=f'streak_{cur}'
                        break
            if event is None and key:
                if key!=self.key:event='round'
                elif revealed and not self.revealed:event='reveal'
                elif calls-self.seen and not revealed:event='received'
        self.initial=False
        self.key=key
        self.seen=calls
        self.revealed=revealed
        self.prop_theme=prop_theme
        self.streaks=streaks
        return event

class BroadcastSounds(QObject):
    def __init__(self,parent=None,*,enabled=False):
        super().__init__(parent)
        self.enabled=enabled
        self.events=CueEvents()
        self.process=QProcess(self)
        self.process.setProcessChannelMode(QProcess.ProcessChannelMode.ForwardedErrorChannel)
        env=QProcessEnvironment.systemEnvironment()
        env.insert('PULSE_SERVER',SERVER)
        self.process.setProcessEnvironment(env)
        self.process.started.connect(self._write)
        self.buffer=b''

    def _write(self):
        self.process.write(self.buffer)
        self.process.closeWriteChannel()

    def update(self,data):
        cue=self.events.update(data)
        if not self.enabled or not cue:return
        # Coalesce bursts rather than overlapping or delaying old sound effects.
        if self.process.state()!=QProcess.ProcessState.NotRunning:return
        self.buffer=pcm(cue)
        self.process.start('pacat',['--playback','--device='+SINK,'--raw','--format=s16le',
                                   '--rate='+str(RATE),'--channels=1','--latency-msec=50'])
