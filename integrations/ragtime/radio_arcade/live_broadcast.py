"""Radio Arcade LIVE 16:9 broadcast board, independent of on-air transport.

Run: python -m radio_arcade.live_broadcast [--db PATH] [--status-file PATH]
For previews: python -m radio_arcade.live_broadcast --demo --windowed
This view never sends RF or changes the receiver. It reads local host state.
"""
from __future__ import annotations
import argparse
import math
import os
import random
import time
from pathlib import Path
from PySide6.QtCore import Qt, QRectF, QTimer
from PySide6.QtGui import QColor, QFont, QFontMetrics, QLinearGradient, QRadialGradient, QPainter, QPainterPath, QPen, QBrush, QPixmap, QIcon
from PySide6.QtWidgets import QApplication, QWidget
from .live_presentation import countdown, VoteMotion, AchievementFeed, ReceptionCelebration, RevealCelebration
from .live_receivers import next_switch, read_status, sdr_grid
from .live_geo_map import paint_geo_map
from .live_sdr_minimap import paint_sdr_minimap
from .live_propagation import PropagationState

BG="#050509"; SURFACE="#141424"; PANEL="#1d1d32"; STROKE="#30304a"
INK="#f5f7ff"; MUTED="#9292ae"; MINT="#46E7B6"; GOLD="#FFCB67"
BLUE="#55B9FF"; PINK="#FF81AD"; PURPLE="#BDA5FF"
ACCENTS=[MINT, BLUE, GOLD, PINK]


from .live_progression import SKY_SHAPES

_WEATHER_THEME_COLORS = {
    'normal': ('#94A3B8', '#141B29'),
    'storm': ('#FFB347', '#3B2409'),
    'flare': ('#FF5C5C', '#450A0A'),
    'flux': ('#46E7B6', '#0A3327'),
    'quiet': ('#55B9FF', '#0C253D'),
}


def pack_round_header(round_code, prop_state: PropagationState | None = None) -> bytes:
    """Pack a 16-bit round code followed by the 2-byte PropagationState."""
    if isinstance(round_code, str):
        code_int = int(round_code.strip().upper()[:4], 16)
    else:
        code_int = int(round_code)
    if not 0 <= code_int <= 0xFFFF:
        raise ValueError("Round code must fit in 16 bits")
    state = prop_state if prop_state is not None else PropagationState()
    return code_int.to_bytes(2, "big") + state.pack()


def unpack_round_header(data: bytes) -> tuple[int, PropagationState | None]:
    """Unpack a 2-byte legacy or 4-byte propagation-aware round header."""
    if not isinstance(data, (bytes, bytearray)) or len(data) not in (2, 4):
        raise ValueError("Round header must be 2 or 4 bytes")
    code_int = int.from_bytes(data[:2], "big")
    prop = PropagationState.unpack(data[2:4]) if len(data) == 4 else None
    return code_int, prop

def sky_progress(total):
    """Return chart index, lit stars, and completed charts at this total."""
    sizes = [len(stars) for _, stars, _ in SKY_SHAPES]
    cycles, offset = divmod(max(0, total-1), sum(sizes))
    if total:
        offset += 1
    chart = cycles * len(sizes)
    for size in sizes:
        if offset <= size:
            return chart, offset, chart + (offset == size)
        offset -= size
        chart += 1


def presentation_model(data,receiver=None,now=None):
    """Pure presentation model. The receiver countdown is never guessed."""
    now=time.time() if now is None else now
    r=data.get('round') or {}
    label,remaining=countdown(data,now)
    timing=data.get('timing') or {}
    phase=data.get('phase')
    duration={
        'accepting': (timing.get('round_minutes') or 0)*60,
        'voting': (timing.get('vote_minutes') or 0)*60,
        'reveal': timing.get('reveal_seconds') or 0,
    }.get(phase,0)
    deadline=data.get('transition_at')
    progress=max(0,min(1,(deadline-now)/duration)) if deadline is not None and duration else None
    rx=receiver or {}
    switch=next_switch(rx,now)
    voting=bool(r.get('voting'))
    ballot=data.get('ballot') if voting else None
    counts=(ballot or {}).get('counts',[])
    leaders=(ballot or {}).get('leaders',[])
    if r.get('revealed'):leaders=r.get('winners',[])
    return dict(phase=data.get('phase') or 'ready', label=label, timer=remaining, progress=progress,
        code=r.get('code'), extended_code=r.get('extended_code'), geo=r.get('geo'), dx=r.get('dx'), battle=r.get('battle'), qrp=r.get('qrp'), title=r.get('title') or 'The party is getting started',
        prompt=r.get('question') or 'Waiting for the next game', choices=r.get('choices',[]),
        voting=voting, revealed=r.get('revealed',False), counts=counts,
        leaders=leaders, total=sum(counts),
        sky=data.get('relay_sky') or {}, scores=data.get('game',[]), all_time=data.get('all_time',[]),
        last_result=data.get('last_result'),
        profiles=data.get('profiles',{}), achievements=data.get('achievements',[]), submissions=len(r.get('entries',[])),
        moves={x['callsign']:x['move'] for x in r.get('entries',[]) if x.get('move')},
        distances={x['callsign']:x['km'] for x in r.get('entries',[]) if x.get('km') is not None},
        participants=[x['callsign'] for x in r.get('entries',[]) if x.get('callsign')],
        receiver=rx.get('receiver') or 'Receiver not reported',
        receiver_country=rx.get('country'),receiver_grid=rx.get('grid'),
        receiver_lat=rx.get('lat'),receiver_lon=rx.get('lon'),
        band=rx.get('band') or data.get('band'),
        switch=switch, rx_state=rx.get('state') or 'idle',
        mode=data.get('mode') or 'standby', pace=(data.get('timing') or {}).get('preset'),
        prop=data.get('prop'), streaks=data.get('streaks') or {})



def vote_tally_label(count,total):
    """Compact figures, keeping the status badge and tally separate."""
    def compact(number):
        if number >= 999_500_000:
            return f'{number/1_000_000_000:.0f}B'
        if number >= 999_500:
            return f'{number/1_000_000:.0f}M' if number >= 10_000_000 else f'{number/1_000_000:.1f}M'
        if number >= 10_000:
            return f'{number/1_000:.0f}K'
        return str(number)
    percent=100*count/total if total else 0
    return f'{compact(count)} / {percent:.0f}%'

class BroadcastCanvas(QWidget):
    """Screen-only display: no transport, controllers, or game mutations."""
    def __init__(self,snapshot,receiver=None,*,demo=False,parent=None,sounds=False):
        super().__init__(parent)
        self.snapshot=snapshot
        self.receiver=receiver or (lambda:{})
        self.demo=demo
        assets=Path(__file__).with_name('web_assets')
        self.brand_icon=QPixmap(str(assets/'arcade-brand-icon.png'))
        self.setWindowIcon(QIcon(self.brand_icon))
        from .live_sounds import BroadcastSounds
        self.sounds=BroadcastSounds(self,enabled=sounds)
        self.motion=VoteMotion()
        self.feed=AchievementFeed()
        self.receptions=ReceptionCelebration()
        self.reveals=RevealCelebration()
        self.phase_key=None
        self.phase_time=time.monotonic()
        self.last_scores=[]
        self.scores_start=time.monotonic()
        self.setWindowTitle('Radio Arcade LIVE — Broadcast' + (' [DEMO]' if demo else ''))
        self.setMinimumSize(960,540)
        self.resize(1440,810)
        self.setAttribute(Qt.WidgetAttribute.WA_OpaquePaintEvent)
        self.timer=QTimer(self)
        self.timer.setInterval(60)
        self.timer.timeout.connect(self.update)
        self.timer.start()

    def keyPressEvent(self,event):
        if event.key()==Qt.Key.Key_Escape:
            self.close()
        elif event.key()==Qt.Key.Key_F11:
            self.showNormal() if self.isFullScreen() else self.showFullScreen()
        else:super().keyPressEvent(event)

    @staticmethod
    def col(value):return QColor(value)

    def box(self,p,x,y,w,h,bg,stroke=None,r=18,sw=1):
        p.setPen(QPen(QColor(stroke),sw) if stroke else Qt.PenStyle.NoPen)
        p.setBrush(QBrush(QColor(bg)))
        p.drawRoundedRect(QRectF(x,y,w,h),r,r)

    def text(self,p,x,y,words,size=24,color=INK,weight=False,max_width=None,align=None):
        font=QFont('DejaVu Sans',int(size));font.setBold(weight)
        p.setFont(font);p.setPen(QColor(color))
        value=str(words)
        if max_width:
            value=QFontMetrics(font).elidedText(value,Qt.TextElideMode.ElideRight,int(max_width))
        metrics=QFontMetrics(font)
        # y refers to top, not baseline.
        if align=='right':x-=metrics.horizontalAdvance(value)
        p.drawText(int(x),int(y+metrics.ascent()),value)
        return metrics.height()

    @staticmethod
    def _wrap_text(value, metrics, width):
        """Wrap on measured glyph widths; handle long URLs/tokens too."""
        result=[]
        for paragraph in str(value).split('\n'):
            if not paragraph:
                result.append('');continue
            line=''
            for word in paragraph.split():
                candidate=f'{line} {word}' if line else word
                if metrics.horizontalAdvance(candidate)<=width:
                    line=candidate
                    continue
                if line:
                    result.append(line)
                    line=''
                # No whitespace inside a long token: break it at the glyph.
                for letter in word:
                    if line and metrics.horizontalAdvance(line+letter)>width:
                        result.append(line)
                        line=''
                    line+=letter
            if line:result.append(line)
        return result or ['']

    @classmethod
    def fitted_lines(cls,value,width,height,*,size=24,min_size=13,max_lines=3,bold=True):
        """Fit readable multi-line text in a fixed broadcast region.

        Shrink only as necessary. Last-resort ellipsis applies solely to
        pathological amounts of text, never to an ordinary second line.
        """
        for point_size in range(size,min_size-1,-1):
            font=QFont('DejaVu Sans',point_size)
            font.setBold(bold)
            metrics=QFontMetrics(font)
            lines=cls._wrap_text(value,metrics,width)
            line_height=metrics.height()
            if len(lines)<=max_lines and len(lines)*line_height<=height:
                return point_size,lines,line_height
        font=QFont('DejaVu Sans',min_size);font.setBold(bold)
        metrics=QFontMetrics(font)
        lines=cls._wrap_text(value,metrics,width)
        last=metrics.elidedText(' '.join(lines[max_lines-1:]),Qt.TextElideMode.ElideRight,int(width))
        return min_size,lines[:max_lines-1]+[last],metrics.height()

    def wrapped(self,p,x,y,value,width,height,*,size=24,min_size=13,max_lines=3,color=INK,bold=True):
        font_size,lines,line_height=self.fitted_lines(value,width,height,size=size,
                        min_size=min_size,max_lines=max_lines,bold=bold)
        for i,line in enumerate(lines):
            self.text(p,x,y+i*line_height,line,font_size,color,bold)
        return len(lines)*line_height

    def paintEvent(self,_event):
        try:
            data=self.snapshot()
            receiver=self.receiver()
            if not isinstance(data,dict):data={}
            if not isinstance(receiver,dict):receiver={}
            now=time.time()
            display=presentation_model(data,receiver,now)
            key=(display['phase'],display['code'])
            if key!=self.phase_key:
                self.phase_key=key;self.phase_time=time.monotonic()
            self.sounds.update(data)
            self.motion.update(data)
            notice=self.feed.update(data)
            reception=self.receptions.update(data)
            reveal=self.reveals.update(data)
            painter=QPainter(self)
            painter.setRenderHint(QPainter.RenderHint.Antialiasing,True)
            painter.setRenderHint(QPainter.RenderHint.TextAntialiasing,True)
            painter.fillRect(self.rect(),QColor(BG))
            # Preserve 16:9 composition if a client resizes the window.
            scale=min(self.width()/1920,self.height()/1080)
            painter.translate((self.width()-1920*scale)/2,(self.height()-1080*scale)/2)
            painter.scale(scale,scale)
            self.draw_board(painter,display,notice)
            if reveal and (display['code']==reveal['code'] or display['revealed']):self.draw_reveal(painter,reveal)
            elif reveal:self.draw_reveal(painter,reveal,compact=True)
            elif reception:self.draw_reception(painter,reception,display['moves'].get(reception[0]) if reception[2]==display['code'] else None,
                                               dict(display['sky'].get('medals',[])).get(reception[0],0))
            painter.end()
        except Exception as exc:
            # Keep rendering alive after a transient SQLite/receiver-status error.
            p=QPainter(self)
            p.fillRect(self.rect(),QColor(BG))
            p.setPen(QColor(GOLD));p.drawText(20,40,'Broadcast state temporarily unavailable')
            p.end()
            self._last_draw_error=str(exc)

    def glass(self,p,x,y,w,h,*,accent=None,glow=False,r=23,fill='#10253A'):
        """Consistent dark-glass card with subtle shadow, rim and top sheen."""
        if glow and accent:
            for n in (13,8,4):
                c=QColor(accent);c.setAlpha(10 if n==13 else 15 if n==8 else 20)
                p.setPen(Qt.PenStyle.NoPen);p.setBrush(c)
                p.drawRoundedRect(QRectF(x-n/2,y-n/2,w+n,h+n),r+n/3,r+n/3)
        shadow=QColor('#01070C');shadow.setAlpha(90)
        p.setPen(Qt.PenStyle.NoPen);p.setBrush(shadow)
        p.drawRoundedRect(QRectF(x+1,y+7,w,h),r,r)
        g=QLinearGradient(x,y,x+w*.45,y+h)
        g.setColorAt(0,QColor(fill))
        g.setColorAt(.54,QColor('#11273C'))
        g.setColorAt(1,QColor('#0C2032'))
        p.setBrush(QBrush(g))
        rim=QColor(accent if accent else '#36536A')
        rim.setAlpha(145 if accent else 175)
        p.setPen(QPen(rim,1.3))
        p.drawRoundedRect(QRectF(x,y,w,h),r,r)
        sheen=QLinearGradient(x,y,x,y+57)
        sheen.setColorAt(0,QColor(255,255,255,17))
        sheen.setColorAt(1,QColor(255,255,255,0))
        path=QPainterPath();path.addRoundedRect(QRectF(x+2,y+2,w-4,h-4),r-1,r-1)
        p.save();p.setClipPath(path);p.fillRect(QRectF(x+2,y+2,w-4,57),QBrush(sheen));p.restore()

    def pill(self,p,x,y,label,*,accent=MINT,fill='#153E3D',w=None,h=31,size=15):
        font=QFont('DejaVu Sans',int(size));font.setBold(True)
        metrics=QFontMetrics(font)
        if w is None:w=metrics.horizontalAdvance(str(label))+32
        self.box(p,x,y,w,h,fill,None,h/2)
        self.text(p,x+16,y+(h-metrics.height())/2,label,size,accent,True,
                  max_width=w-30)
        return w

    def fitted_text(self,p,x,y,value,width,*,size=64,min_size=18,color=INK,bold=True):
        """Single-line type scaled to fit, never paint beyond the assigned card."""
        for pt in range(size,min_size-1,-1):
            font=QFont('DejaVu Sans',pt);font.setBold(bold)
            if QFontMetrics(font).horizontalAdvance(str(value))<=width:
                return self.text(p,x,y,value,pt,color,bold)
        return self.text(p,x,y,value,min_size,color,bold,max_width=width)

    def atmosphere(self,p):
        # A quiet, single backdrop. Reserve bright accents for live game states.
        g=QLinearGradient(0,0,1920,1080)
        g.setColorAt(0,QColor('#091521'));g.setColorAt(1,QColor('#101C30'))
        p.fillRect(QRectF(0,0,1920,1080),QBrush(g))

    def draw_board(self,p,d,notice):
        self.atmosphere(p)
        now=time.monotonic();phase=d['phase'];vote=d['voting'];code=d['code'] or '----'
        participants=d['participants'];scores=d['scores'][:8]
        active=phase not in ('ready','ended','standby')
        stage,accent=('TEAM BATTLE',PINK) if d.get('battle') else ('DISTANCE CHALLENGE',MINT) if d.get('dx') else ('QRP CHALLENGE',GOLD) if d.get('qrp') else ('MAP CHALLENGE',BLUE) if d.get('geo') else ('LIVE BALLOT',PURPLE) if vote else ('ON THE AIR',BLUE)
        # One simple masthead. A separate hero row contains the actionable information.
        if self.brand_icon.isNull():
            self.box(p,40,30,64,64,'#153E3D',None,16)
            self.text(p,54,44,'RA',23,MINT,True)
        else:
            p.save()
            p.setRenderHint(QPainter.RenderHint.SmoothPixmapTransform)
            p.drawPixmap(QRectF(40,30,64,64),self.brand_icon,QRectF(self.brand_icon.rect()))
            p.restore()
        self.text(p,124,31,'RADIO ARCADE',32,INK,True)
        self.pill(p,508,43,'DEMO' if self.demo else 'LIVE',accent=BG,fill=GOLD if self.demo else MINT,w=125,h=34,size=16)
        self.text(p,125,77,'THE ON-AIR GAME SHOW',13,MUTED,True)
        self.fitted_text(p,700,42,d['title'],740,size=25,min_size=17,color=INK)
        prop = d.get('prop')
        if isinstance(prop, dict) and prop.get('pill_text'):
            theme = prop.get('theme', 'normal')
            accent_c, fill_c = _WEATHER_THEME_COLORS.get(theme, _WEATHER_THEME_COLORS['normal'])
            pill_w = min(460, max(250, len(prop['pill_text']) * 11 + 32))
            if theme in ('storm', 'flare'):
                period = 1.0 if theme == 'flare' else 1.8
                pulse = 0.5 + 0.5 * math.sin(2 * math.pi * now / period)
                c = QColor(fill_c)
                c.setAlphaF(0.65 + 0.35 * pulse)
                p.save()
                p.setPen(QPen(QColor(accent_c), 1.5 + pulse))
                p.setBrush(c)
                p.drawRoundedRect(QRectF(700, 77, pill_w, 28), 14, 14)
                p.restore()
                self.text(p, 700, 81, prop['pill_text'], 13, accent_c, True, max_width=pill_w, align='center')
            else:
                self.pill(p, 700, 77, prop['pill_text'], accent=accent_c, fill=fill_c, w=pill_w, h=28, size=13)
        if participants:
            self.text(p,1500,29,f'LAST HEARD  /  {len(participants)} IN PLAY',13,accent,True)
            latest=participants[-1]
            km=d['distances'].get(latest)
            self.fitted_text(p,1500,49,latest,350,size=24,min_size=17,color=INK)
            if km is not None:
                self.text(p,1500,87,f'{km:,.0f} km',14,accent,True)
        else:
            self.pill(p,1500,40,stage,accent=accent,fill=PANEL,w=350,h=43,size=17)
        p.setPen(QPen(QColor(STROKE),1));p.drawLine(40,114,1880,114)
        # Keep the clock and progress bar visible next to the join code.
        self.box(p,40,132,700,164,SURFACE,STROKE,20)
        seconds=self._seconds(d['timer'])
        taking_entries=phase in ('accepting','voting') and not d['revealed'] and seconds!=0
        final_seconds=taking_entries and seconds is not None and 0 < seconds <= 10
        timer_accent=PINK if final_seconds else GOLD
        self.text(p,72,148,d['label'].upper(),19,MUTED,True)
        self.fitted_text(p,70,184,d['timer'],630,size=70,min_size=46,color=timer_accent)
        self.box(p,762,132,528,164,SURFACE,STROKE,20)
        self.text(p,796,148,'GAME CODE',19,BLUE,True)
        self.fitted_text(p,796,178,code,458,size=55,min_size=40,color=INK)
        if d.get('extended_code'):
            self.fitted_text(p,796,253,'EXTENDED  '+d['extended_code'],458,size=15,min_size=12,color=MUTED)
        self.box(p,1312,132,568,164,'#123332',None,20)
        progress=d['progress']
        if progress is not None or final_seconds:
            self.box(p,72,278,628,6,'#304359',None,3)
            fraction=progress if progress is not None else seconds/10
            if fraction>0:
                self.box(p,72,278,max(3,628*fraction),6,timer_accent,None,3)
        checkin=bool(d.get('dx') or d.get('qrp'))
        roster_label = ('VOTED THIS ROUND' if vote else 'CHECKED IN THIS ROUND' if checkin
                        else 'MOVES RECEIVED' if d.get('battle') else 'ANSWERED THIS ROUND')
        self.text(p,1340,149,roster_label,16,accent,True)
        self.text(p,1843,149,str(len(participants)),16,INK,True,align='right')
        if participants:
            page_size = 8
            pages = (len(participants)+page_size-1)//page_size
            page = int((now-self.phase_time)/5)%pages
            for i,call in enumerate(participants[::-1][page*page_size:(page+1)*page_size]):
                x=1340+(i%4)*129
                y=181+(i//4)*31
                self.box(p,x,y,122,27,PANEL,None,5)
                self.fitted_text(p,x+5,y+3,call,112,size=13,min_size=9,color=INK)
            if pages>1:
                self.text(p,1800,150,f'{page+1}/{pages}',12,MUTED,align='right')
        else:
            self.text(p,1340,191,'No responses yet',16,MUTED)
        if taking_entries:
            verb = 'transmit your check-in' if checkin else 'transmit your vote' if vote else 'transmit your move' if d.get('battle') else 'transmit your answer'
            instruction = f'Open Live Games, load the code, and {verb}.'
        elif active:
            instruction = 'Watch for your callsign in the results.'
        else:
            instruction = 'Open Live Games and choose the live show.'
        self.fitted_text(p,1340,260,instruction,510,size=15,min_size=12,color=MINT)
        # One large question panel, giving most of the screen to actual play.
        self.box(p,40,316,1250,560,SURFACE,accent,22)
        tag='BARRICADE' if d.get('battle') else 'DX CHALLENGE' if d.get('dx') else 'LIVE VOTE' if vote else 'QRP CHECK-IN' if d.get('qrp') else 'PICK A MARKER' if d.get('geo') else 'QUESTION'
        self.pill(p,72,338,tag,accent=BG,fill=accent,w=200,h=34,size=15)
        if d['revealed']:self.pill(p,1094,338,'REVEALED',accent=MINT,fill='#164940',w=158,h=34,size=14)
        self.wrapped(p,72,389,d['prompt'],1180,106,size=34,min_size=19,max_lines=3,color=INK,bold=True)
        p.setPen(QPen(QColor(STROKE),1));p.drawLine(72,503,1258,503)
        options=d['choices'][:4]
        if d.get('dx'):
            dx=d['dx'];leaders=dx.get('leaders',[])
            if leaders:
                top=leaders[0]
                self.box(p,72,522,545,278,'#173C3A',None,18)
                self.text(p,98,540,'LONGEST RECEPTION',19,MINT,True)
                self.fitted_text(p,98,581,f"{top['km']:,.0f} km",490,size=62,min_size=40,color=GOLD)
                self.fitted_text(p,98,678,top['callsign'],490,size=30,min_size=20,color=INK)
                self.wrapped(p,98,735,'via '+top['receiver'],480,48,size=18,min_size=13,max_lines=2,color=MUTED,bold=False)
                self.text(p,644,529,'DX RANKING',19,MUTED,True)
                for i,entry in enumerate(leaders[:4]):
                    y=573+i*54
                    self.box(p,642,y,610,47,'#173B3C' if i==0 else PANEL,None,10)
                    self.fitted_text(p,657,y+8,str(i+1)+'.  '+entry['callsign'],330,size=21,min_size=15,color=INK)
                    self.text(p,1233,y+8,f"{entry['km']:,.0f} km",20,MINT,True,align='right')
            else:
                self.text(p,76,562,'Be the first station to check in',34,MINT,True)
                self.wrapped(p,76,628,'Load the code and transmit your check-in to set the distance to beat.',1120,112,size=25,min_size=17,max_lines=3,color=INK,bold=False)
            self.fitted_text(p,76,826,f"{dx['checked_in']} CHECKED IN   ·   {dx['located']} SCORED   ·   SELF-REPORTED GRIDS",1170,size=18,min_size=13,color=MUTED)
        elif d.get('qrp'):
            qrp=d['qrp'];leaders=qrp.get('leaders',[])
            self.text(p,76,524,'WEAKEST DECODED SIGNAL WINS',22,MINT,True)
            if leaders:
                for i,row in enumerate(leaders[:5]):
                    y=568+i*49
                    self.box(p,76,y,1176,44,'#173B3C' if i==0 else PANEL,None,9)
                    self.fitted_text(p,93,y+7,f"{i+1}. {row['callsign']}",680,size=23,min_size=15,color=INK)
                    self.text(p,1229,y+7,f"{row['snr']:+.1f} dB",25,GOLD if i==0 else MINT,True,align='right')
            else:self.text(p,76,600,'Waiting for a measured reception',30,MUTED,True)
            self.text(p,76,828,f"{qrp['checked_in']} HEARD · {qrp['measured']} MEASURED",17,MUTED,True)
        elif d.get('battle'):
            from .live_progression import ACTIONS,ACTION_HELP
            battle=d['battle'];revealed=d['revealed']
            self.draw_barricade_field(p,d,now)
            for i,(action,help_text) in enumerate(zip(ACTIONS,ACTION_HELP)):
                x=75+(i%2)*595;y=673+(i//2)*72
                self.box(p,x,y,575,64,'#172E42',None,10)
                self.box(p,x+10,y+11,40,40,ACCENTS[i],None,8)
                self.text(p,x+21,y+16,chr(65+i),20,BG,True)
                self.text(p,x+62,y+4,action.upper(),18,INK,True)
                self.fitted_text(p,x+62,y+30,help_text,495,size=16,min_size=13,color=MUTED)
            status=('No winner · draw or missing team' if not battle.get('winners') else battle['winners'][0]+' wins · highest integrity') if revealed else 'PROJECTED INTEGRITY  ·  ONE MOVE PER STATION  ·  FINAL AT THE BUZZER'
            waiting=[side for side,counts in battle['teams'].items() if not sum(counts)]
            if not revealed and len(waiting)==1:
                status=f'WAITING FOR {waiting[0].upper()}  ·  CO-OP TRAINING FORT IF NO OPPONENT JOINS'
            self.fitted_text(p,76,832,status,1170,size=16,min_size=12,color=MUTED)
        elif d.get('geo'):
            geo=d['geo'];paint_geo_map(p,QRectF(76,522,1178,305),geo['markers'],reveal=geo.get('answer') if d['revealed'] else None,show_grey_line=bool(geo.get('show_grey_line')))
            self.text(p,76,838,'CHOOSE THE MAP MARKER  ·  A / B / C / D',16,MUTED,True)
        elif not options:
            self.text(p,76,572,'Next round starting soon',34,MUTED,True)
        else:
            n=len(options);gap=10;height=min(142,(332-gap*(n-1))//n)
            for i,choice in enumerate(options):
                y=522+i*(height+gap);leading=i in d['leaders'];newvote=vote and self.motion.pulse(i)
                accent=MINT if leading else ACCENTS[i]
                self.box(p,72,y,1186,height,'#16413D' if leading else '#172E42',MINT if leading else None,12)
                bars=self.motion.values() if vote else [];fraction=bars[i] if i<len(bars) else 0
                if fraction>0:
                    p.save();p.setOpacity(.17);self.box(p,76,y+4,max(2,1178*fraction),height-8,MINT if leading else BLUE,None,9);p.restore()
                    self.box(p,76,y+height-8,max(2,1178*fraction),4,MINT if leading else BLUE,None,2)
                iy=y+(height-46)/2;self.box(p,87,iy,46,46,accent,None,10)
                self.text(p,100,iy+7,chr(65+i),22,BG,True)
                reserve=350 if vote else 156 if d['revealed'] and leading else 18
                size,lines,lh=self.fitted_lines(choice,1100-reserve,height-14,size=26 if n<=2 else 23,min_size=14,max_lines=3 if n<=2 else 2)
                for j,line in enumerate(lines):self.text(p,150,y+(height-len(lines)*lh)/2+j*lh,line,size,INK,True)
                if vote:
                    count=d['counts'][i] if i<len(d['counts']) else 0
                    if leading or newvote:self.pill(p,894,y+(height-30)/2,'LEADING' if leading else 'NEW VOTE',accent=MINT if leading else GOLD,fill='#153D39',w=128,h=30,size=12)
                    self.text(p,1235,y+(height-30)/2,vote_tally_label(count,d['total']),20,accent,True,align='right')
                elif d['revealed'] and leading:self.pill(p,1088,y+(height-32)/2,'WINNER',accent=MINT,fill='#164940',w=145,h=32,size=15)
        self.draw_sky(p,d['sky'],now)
        self.box(p,1312,567,568,309,SURFACE,STROKE,20)
        self.text(p,1340,580,'EVENT STANDINGS',16,GOLD,True)
        medals=dict(d['sky'].get('medals',[]))
        for i,row in enumerate(scores):
            if i==0 or row.get('points')!=scores[i-1].get('points'):
                rank=i+1
            y=605+i*19
            self.text(p,1340,y,str(rank),15,GOLD if rank==1 else MUTED,True)
            self.fitted_text(p,1383,y,self.player_label(row.get('callsign','?'),d.get('profiles',{})),325,size=14,min_size=11,color=INK)
            count=medals.get(row.get('callsign'))
            if count:self.text(p,1745,y,f'★ {count}',14,GOLD,True,align='right')
            self.text(p,1840,y,f"{row.get('points',0):,}",14,GOLD,True,align='right')
        if not scores:
            self.text(p,1340,623,'Points appear after the reveal.',18,MUTED)
        p.setPen(QPen(QColor(STROKE),1));p.drawLine(1338,761,1854,761)
        previous=d.get('last_result')
        self.text(p,1340,773,'PREVIOUS ANSWER',15,MUTED,True)
        if previous:
            self.text(p,1843,773,previous['code'],14,GOLD,True,align='right')
            self.text(p,1340,798,previous.get('question',''),13,MUTED,max_width=512)
            self.wrapped(p,1340,819,previous.get('answer',''),510,49,size=20,min_size=13,max_lines=2,color=GOLD,bold=True)
        else:self.text(p,1340,811,'No completed rounds yet',17,MUTED)
        # A low-profile radio status strip is replaced by the existing big
        # reception/results celebration when a station is featured.
        self.box(p,40,898,1840,147,SURFACE,STROKE,20)
        self.text(p,66,919,'CURRENT RECEIVER',15,MINT,True)
        self.fitted_text(p,66,950,d['receiver'],662,size=24,min_size=14,color=INK)
        meta=' · '.join(x for x in (d.get('receiver_country'),d.get('receiver_grid'),d['band']) if x)
        self.fitted_text(p,66,991,meta or d['rx_state'].replace('_',' ').upper(),640,size=17,min_size=12,color=MUTED)
        paint_sdr_minimap(p,QRectF(740,918,215,104),d.get('receiver_lat'),d.get('receiver_lon'),seconds=now)
        p.setPen(QPen(QColor(STROKE),1));p.drawLine(986,917,986,1026)
        self.text(p,1012,919,'NEXT RECEIVER',15,MUTED,True)
        switch=d['switch']
        if switch:
            self.fitted_text(p,1012,950,switch['next'],605,size=23,min_size=14,color=INK)
            self.fitted_text(p,1012,991,' · '.join(x for x in (switch.get('country'),switch.get('grid')) if x) or 'PLANNED SWITCH',590,size=17,min_size=12,color=MUTED)
            self.fitted_text(p,1635,945,switch['label'],216,size=32,min_size=22,color=GOLD)
        else:self.text(p,1012,965,'No scheduled switch',22,MUTED)
        # Other achievements keep a distinct readable home without competing
        # with the roster; reception celebrations retain the full lower third.
        if notice and notice.get('title') not in ('Answer received','Check-in heard'):
            self.fitted_text(p,1012,1018,notice.get('callsign','')+' · '+notice.get('title',''),825,size=13,min_size=10,color=GOLD)

    def draw_barricade_field(self,p,d,now):
        from .live_progression import ACTIONS, TEAMS, team_for

        battle=d['battle']
        self.box(p,75,518,1178,143,'#100b20','#523179',14)
        p.save()
        p.setClipRect(QRectF(82,620,1164,34))
        floor=QLinearGradient(0,620,0,655)
        floor.setColorAt(0,QColor('#211136'))
        floor.setColorAt(1,QColor('#100b20'))
        p.fillRect(QRectF(82,620,1164,35),QBrush(floor))
        p.setPen(QPen(QColor('#563580'),1))
        for x in range(88,1250,76):
            p.drawLine(int(666+(x-666)*.58),620,x,655)
        for y in (621,628,638,653):
            p.drawLine(82,y,1246,y)
        p.restore()
        latest=next(reversed(d['moves']),None)
        move_key=(d['code'],len(d['moves']),latest)
        if getattr(self,'battle_move_key',None)!=move_key:
            self.battle_move_key=move_key
            self.battle_move_at=now
        age=now-self.battle_move_at
        team=team_for(latest) if latest else None
        move=d['moves'].get(latest)
        colors=('#00f5ff','#ffcb67')
        for i,(side,color) in enumerate(zip(TEAMS,colors)):
            x=100 if i==0 else 944
            fort=394 if i==0 else 835
            hp=battle['health'][side]
            counts=battle['teams'][side]
            self.text(p,x,525,side.upper(),20,color,True)
            self.text(p,x,553,f'{hp:.1f} INTEGRITY',16,INK,True)
            self.box(p,x,580,270,8,'#35465A',None,3)
            if hp:self.box(p,x,580,270*hp/140,8,color,None,3)
            self.fitted_text(p,x,594,'  '.join(f'{action[0]} {n}' for action,n in zip(ACTIONS,counts)),270,size=15,min_size=12,color=MUTED)
            if side in battle['winners']:
                self.text(p,x+270,530,'AHEAD',13,GOLD,True,align='right')
            self.draw_relay_fort(p,fort,i,color,hp,now)
        if team and age<3.2:
            side=TEAMS.index(team)
            origin,target=(495,835) if side==0 else (835,495)
            color=colors[side]
            self.fitted_text(p,505,532,f'{latest} · {move.upper()}',320,size=19,min_size=12,color=color)
            t=min(1,age/1.15)
            if move=='Attack':
                x=origin+(target-origin)*t
                y=613-43*math.sin(math.pi*t)
                direction=1 if target>origin else -1
                if t<1:
                    self.box(p,min(x,x-25*direction),y-3,25,6,color,None,3)
                    self.box(p,x-6,y-5,12,10,INK,None,4)
            elif move=='Scout':
                x=origin+(target-origin)*.65*math.sin(math.pi*t)
                self.box(p,x-18,568,36,6,color,None,3)
                self.box(p,x-9,563,18,13,'#201337',color,3)
                self.box(p,x-4,567,8,4,INK,None,2)
                p.setPen(QPen(QColor(color),1,Qt.PenStyle.DashLine))
                p.drawLine(int(x),577,int(x),619)
            elif move=='Build':
                for j in range(3):
                    x=origin+(-1 if side==0 else 1)*(12+j*21)
                    self.box(p,x-6,625-t*48+j*5,13,10,'#201337',color,2)
            elif move=='Repair':
                for j in range(3):
                    x=origin+(-1 if side==0 else 1)*(12+j*21)
                    y=621-t*47+j*5
                    p.fillRect(QRectF(x-6,y-2,12,4),QColor(MINT))
                    p.fillRect(QRectF(x-2,y-6,4,12),QColor(MINT))
            if move=='Attack' and t==1 and age<1.65:
                for dx,dy in ((-10,-12),(5,-21),(15,0),(-14,8)):
                    p.fillRect(QRectF(target+dx,613+dy,7,7),QColor(PINK))
        elif not d['moves']:
            self.fitted_text(p,503,543,'MAKE THE FIRST MOVE',324,size=17,min_size=12,color=MUTED)

    def draw_relay_fort(self,p,x,side,color,integrity,now):
        """A team-colored antenna, armor plates, and a core driven by integrity."""
        center=x+50
        core=QColor(color if integrity>35 else PINK)
        p.setPen(QPen(QColor(color),2))
        p.drawLine(center,550,center,586)
        p.drawLine(center-14,582,center,554)
        p.drawLine(center+14,582,center,554)
        radius=5+((now+side*.45)%1.35)*12
        p.save()
        p.setOpacity(.5*(1-(radius-5)/16.2))
        p.setBrush(Qt.BrushStyle.NoBrush)
        p.drawEllipse(QRectF(center-radius,550-radius,2*radius,2*radius))
        p.restore()
        self.box(p,center-3,547,6,6,color,None,3)
        self.box(p,x-6,634,113,10,'#2e1848',color,4)
        self.box(p,x,592,101,44,'#231337',color,6)
        for slot in range(3):
            self.box(p,x+8+slot*30,584,24,14,'#2e1848',color,3)
        self.box(p,center-15,604,30,24,'#100b20',core.name(),5)
        if integrity>0:
            self.box(p,center-8,611,16,10,core.name(),None,3)
        for plate in range(4):
            px=x+8+plate*23
            fill=color if integrity>plate*35 else '#51366b'
            p.fillRect(QRectF(px,631,16,2),QColor(fill))

    def draw_sky(self,p,sky,now):
        """Each accepted entry lights one star in the event's shared sky."""
        total=sky.get('total',0)
        current_chart, progress, completed = sky_progress(total)
        key=(sky.get('event'),total)
        previous=getattr(self,'sky_key',None)
        if previous!=key:
            same_event=previous is not None and previous[0]==key[0]
            self.sky_arrival=now if same_event else now-4
            if not same_event:
                self.sky_encore_until=0
            elif completed>sky_progress(previous[1])[2]:
                self.sky_encore_until=now+4
                self.sky_completed=total if current_chart < completed else total-progress
                _, crew_size, _ = sky_progress(self.sky_completed)
                end=len(sky['recent'])-(total-self.sky_completed)
                self.sky_crew=sky['recent'][end-crew_size:end]
            self.sky_key=key
        encore=now<self.sky_encore_until
        shown=self.sky_completed if encore else total
        chart, lit, _ = sky_progress(shown)
        name, stars, links = SKY_SHAPES[chart % len(SKY_SHAPES)]
        calls=self.sky_crew if encore else sky.get('recent',[])[-lit:] if lit else []
        color=(MINT,BLUE,PINK,GOLD)[chart%4]
        age=now-self.sky_arrival
        complete=lit==len(stars)
        self.box(p,1312,316,568,239,'#101E38',GOLD if complete else color,20,2)
        if encore:
            elapsed=4-(self.sky_encore_until-now)
            # A short marquee gives the contributors the whole masthead.
            self.box(p,661,24,1218,78,'#20253E',GOLD,17)
            self.text(p,688,29,name.upper()+' COMPLETE   /   +1 CREW MEDAL PER STATION',14,GOLD,True)
            self.fitted_text(p,688,53,'   ·   '.join(calls),1150,size=24,min_size=13,color=INK)
            p.save()
            for j in range(34):
                x=1332+(j*79+int(elapsed*(8+j%6)))%528
                y=354+(j*37+int(elapsed*(21+j%13)))%138
                p.setPen(QPen(QColor(ACCENTS[j%4]),2))
                p.drawLine(x,y,x+2,y+4)
            p.restore()
        self.text(p,1336,329,'CONSTELLATION',18,color,True)
        self.text(p,1852,330,f'{chart+1:02d}  /  '+name.upper(),16,INK,True,align='right')
        for j in range(40):
            x=1330+(j*137)%527
            y=372+(j*j*17)%127
            p.setPen(QColor('#38506D'))
            p.drawPoint(x,y)
        positions = [(1341+x, 331+y) for x,y in stars]
        for start,end in links:
            connected = max(start,end)<lit
            p.setPen(QPen(QColor(color if connected else STROKE),3 if connected else 1))
            p.drawLine(*positions[start],*positions[end])
        for i,(x,y) in enumerate(positions):
            filled=i<lit
            if filled:
                glow=QRadialGradient(x,y,28)
                glow.setColorAt(0,QColor(color));glow.setColorAt(1,QColor(0,0,0,0))
                p.setPen(Qt.PenStyle.NoPen);p.setBrush(QBrush(glow))
                p.drawEllipse(QRectF(x-28,y-28,56,56))
            radius=9 if filled else 5
            p.setPen(QPen(QColor(color if filled else MUTED),2))
            p.setBrush(QColor(INK if filled else BG))
            p.drawEllipse(QRectF(x-radius,y-radius,2*radius,2*radius))
            if filled:
                self.fitted_text(p,x-46,y+12,calls[i],100,size=13,min_size=9,color=INK)
            if age<1.6 and filled and (complete or i==lit-1):
                p.save();p.setOpacity(1-age/1.6);p.setBrush(Qt.BrushStyle.NoBrush)
                ring=10+age*24
                p.drawEllipse(QRectF(x-ring,y-ring,2*ring,2*ring));p.restore()
        message=(f'{calls[-1]} completed the {name}!' if complete else
                 f'{len(stars)-lit} more stations to complete the {name}')
        self.fitted_text(p,1338,502,message,502,size=22,min_size=16,color=GOLD if complete else INK)
        medals=sky.get('medals',[])
        if medals:
            call,count=medals[int(now/4)%len(medals)]
            footer=f'{completed:,} COMPLETE   /   {call} · {count} CREW MEDAL'+('S' if count!=1 else '')
        else:
            footer='CREW MEDALS EARN GOLD STARS ON AIR'
        self.fitted_text(p,1338,534,footer,500,size=13,min_size=10,color=MUTED)

    def draw_reveal(self,p,result,compact=False):
        """Celebrate points in the question area; keep the current code and clock visible."""
        awards,page,pages=self.reveals.page()
        if compact:
            # A new round may already be accepting answers; do not hide its question.
            self.box(p,40,898,1840,147,'#163E38',GOLD,24,2)
            self.fitted_text(p,76,910,'ROUND '+result['code']+' · '+result.get('answer',''),1750,size=23,min_size=14,color=GOLD)
            for i,row in enumerate(awards):
                x=76+(i%4)*445;y=953+(i//4)*41
                self.fitted_text(p,x,y,row['callsign']+'  +'+str(row['points'])+' PTS',425,size=19,min_size=13,color=MINT if row['points'] else MUTED)
            return
        self.box(p,40,316,1250,560,'#153C39',GOLD,22,2)
        self.pill(p,76,338,'ROUND RESULTS',accent=BG,fill=GOLD,w=218,size=16)
        self.text(p,315,341,'ROUND '+result['code'],18,MUTED,True)
        self.wrapped(p,76,389,result.get('answer',''),1165,110,size=38,min_size=20,
                     max_lines=2,color=GOLD,bold=True)
        all_awards=result.get('awards',[])
        winners=sum(x['points']>0 for x in all_awards)
        if result.get('answer','').endswith(' · Co-op'):
            self.text(p,76,513,'CO-OP RESULT  /  TRAINING FORT',19,MINT,True)
            for i,row in enumerate(awards):
                x=76+(i%2)*590;y=558+(i//2)*74
                self.box(p,x,y,570,62,'#184A43',MINT,10)
                self.fitted_text(p,x+15,y+13,row['callsign'],340,size=23,min_size=14,color=INK)
                self.text(p,x+550,y+13,'CREW',18,MINT,True,align='right')
            return
        self.text(p,76,513,f'{winners} SCORING OPERATORS  /  {sum(x["points"] for x in all_awards):,} POINTS AWARDED',19,MINT,True)
        if not awards:
            self.text(p,76,606,'No submissions scored this round',28,MUTED,True)
        for i,row in enumerate(awards):
            x=76+(i%2)*590;y=558+(i//2)*74
            points=row['points']
            self.box(p,x,y,570,62,'#184A43' if points else '#23374A',MINT if points else None,10)
            self.fitted_text(p,x+15,y+13,row['callsign'],340,size=23,min_size=14,color=INK)
            self.text(p,x+550,y+13,f'+{points:,} PTS',22,GOLD if points else MUTED,True,align='right')
        if pages>1:self.text(p,1250,513,f'PAGE {page}/{pages}',16,MUTED,True,align='right')

    @staticmethod
    def player_label(call,profiles):
        profile=profiles.get(call,{})
        team={'Cyan':'🔵','Amber':'🟠'}.get(profile.get('team'),'')
        badges=''.join(x['emoji'] for x in profile.get('badges',[])[-3:])
        return ' '.join(x for x in (team,call,badges) if x)

    def draw_reception(self,p,reception,move=None,medals=0):
        """Big animated lower-third; question, clock and codes stay readable."""
        call,title,code=reception[:3]
        distance=reception[3] if len(reception)>3 else {}
        remaining=max(0,self.receptions.until-self.receptions.clock())
        age=4.5-remaining
        entrance=min(1,max(0,age/.35))
        exit_=min(1,remaining/.3)
        opacity=min(entrance,exit_)
        p.save();p.setOpacity(opacity)
        # Use the receiver-info strip temporarily, not the question or options.
        y=898+int((1-entrance)**3*140)
        self.box(p,40,y,1840,147,'#0B302F',MINT,24,3)
        self.box(p,60,y+17,112,112,'#46E7B6',None,24)
        pulse=min(1,max(0,age/1.1))
        p.save();p.setOpacity(1-pulse)
        p.setPen(QPen(QColor(MINT),4));p.setBrush(Qt.BrushStyle.NoBrush)
        radius=40+30*pulse
        p.drawEllipse(QRectF(116-radius,y+73-radius,2*radius,2*radius))
        p.restore()
        self.text(p,79,y+30,'RX',44,BG,True)
        self.text(p,200,y+13,(move.upper()+'  ·  MOVE RECEIVED') if move else title+'  ·  YOU MADE IT ON AIR!',23,GOLD,True)
        self.fitted_text(p,200,y+47,call,775,size=57,min_size=35,color=INK)
        if medals:
            self.text(p,200,y+119,f'★ {medals} CREW MEDAL'+('S' if medals!=1 else ''),11,GOLD,True)
        self.pill(p,1520,y+48,'ROUND '+code,accent=MINT,fill='#164940',w=290,h=50,size=22)
        if distance.get('km') is not None:
            detail=f"{distance['km']:,.0f} km"
            if distance.get('multiplier') is not None:detail+=f"  ·  {distance['multiplier']:.2f}× SCORE"
            self.fitted_text(p,1000,y+53,detail,498,size=23,min_size=15,color=MINT)
        self.text(p,1290,y+105,'SIGNAL CONFIRMED',17,MINT,True)
        p.restore()

    @staticmethod
    def _seconds(value):
        try:
            pieces=[int(x) for x in value.split(':')]
            return sum(v*60**i for i,v in enumerate(reversed(pieces)))
        except (AttributeError,ValueError):return None


class DemoSource:
    """Explicit synthetic local display for preview; not attached to RF."""
    def __init__(self,game='trivia'):
        from .live_games import LiveGames
        self.base=time.time()
        self.start=time.monotonic()
        self.clock=time.time
        self.live=LiveGames(':memory:',self.clock)
        self.live.start(1,mode='fixed' if game=='barricade' else 'party',game=game,bands=['40m','20m','2m'],vote_minutes=1,reveal_seconds=9)
        self.sent=set()
        self.receivers=['Pacific Northwest SDR','Berlin SDR','Mid-Atlantic SDR']
        self.positions=[(45.55,-122.6),(52.5,13.4),(39.1,-76.6)]
        self.countries=['United States','Germany','United States']
        self.step=0
    def snapshot(self):
        from .live_games import submission
        self.live.tick()
        r=self.live.snapshot()['round']
        if r and not r['revealed']:
            elapsed=max(0,self.clock()-(r['deadline']-60))
            target=min(6,int(elapsed//8))
            for i in range(target):
                key=(r['code'],i)
                if key not in self.sent:
                    source=['AG7SU','K7ABC','N0AAA','W7XYZ','VE7ABC','K6AAA'][i]
                    if r['game_key']=='dx_checkin':
                        from .live_dx import checkin_packet
                        grid=['CN85','EM10','FN31','IO91','DO30','PM95'][i]
                        packet=checkin_packet(source,r['code'],grid)
                    else:
                        answer='ABCD'[(i+int(r['code'][-1],16))%len(r['choices'])]
                        packet=submission(source,r['code'],answer,grid=['CN85','EM10','FN31','IO91','DO30','PM95'][i] if not r.get('voting') else None)
                    loc=self.positions[i%3]
                    self.live.receive(packet,receiver=f'kiwi-{i%3}',band=['40m','20m','2m'][i%3],
                                      receiver_lat=loc[0],receiver_lon=loc[1],snr=[-3.2,4.1,-9.8,-12.4,0.5,-6.7][i])
                    self.sent.add(key)
        return self.live.snapshot()
    def receiver(self):
        elapsed=time.monotonic()-self.start
        i=int(elapsed//30)%3
        return {'state':'kiwi_requested','receiver':self.receivers[i],
                'band':['40m','20m','2m'][i], 'jump_at':time.time()+30-elapsed%30,
                'next_receiver':self.receivers[(i+1)%3],
                'lat':self.positions[i][0],'lon':self.positions[i][1],
                'country':self.countries[i],
                'next_country':self.countries[(i+1)%3],
                'grid':sdr_grid(None,*self.positions[i]),
                'next_grid':sdr_grid(None,*self.positions[(i+1)%3])}


def show_broadcast(parent):
    """Launch a separate non-blocking display from the host control window."""
    source=parent.engine
    if source is None:return None
    current=getattr(parent,'_live_broadcast',None)
    if current is not None and current.isVisible():
        current.raise_();current.activateWindow();return current
    status_path=os.environ.get('RADIO_ARCADE_RECEIVER_STATUS_FILE','/run/radio/tuning-status.json')
    board=BroadcastCanvas(source.live_games.snapshot,
                          lambda:read_status(status_path),parent=None)
    parent._live_broadcast=board
    board.show()
    return board


def main(argv=None):
    p=argparse.ArgumentParser(description=__doc__)
    p.add_argument('--db',type=Path,help='Local Arcade Live SQLite database, no radio required')
    p.add_argument('--status-file',default='/run/radio/tuning-status.json')
    p.add_argument('--demo',action='store_true',help='Synthetic players and receivers; never sends RF')
    p.add_argument('--demo-game',choices=('trivia','minority','geography','dx_checkin','barricade','qrp'),default='trivia',
                   help='First simulated minigame (requires --demo)')
    p.add_argument('--windowed',action='store_true')
    p.add_argument('--sounds',action='store_true',help='Play broadcast-only effects through broadcast_fx')
    args=p.parse_args(argv)
    if args.demo and args.db:p.error('--demo and --db cannot be combined')
    app=QApplication.instance() or QApplication([])
    if args.demo:
        demo=DemoSource(game=args.demo_game)
        snapshot,receiver=demo.snapshot,demo.receiver
    else:
        from .live_games import LiveGames
        from .store import default_data_dir
        db=args.db or default_data_dir()/'radio-arcade.sqlite3.live.sqlite3'
        if not db.is_file():p.error(f'Live host database not found: {db}')
        live=LiveGames(db)
        snapshot=live.snapshot
        receiver=lambda:read_status(args.status_file)
    from .live_feed_http import start_from_env
    server=start_from_env(snapshot,receiver)
    if server:print(f'Arcade Live public read-only feed listening on {server.address[0]}:{server.address[1]}',flush=True)
    window=BroadcastCanvas(snapshot,receiver,demo=args.demo,sounds=args.sounds)
    window.show() if args.windowed else window.showFullScreen()
    try:return app.exec()
    finally:
        if server:server.close()
        if not args.demo:live.close()


if __name__=='__main__':
    raise SystemExit(main())
