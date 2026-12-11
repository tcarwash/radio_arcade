"""Integrated Arcade Live player: select code and answer without modal dialogs.

Entering/changing/choosing is entirely local. Only pressing the explicitly
labelled Transmit button invokes an RF operation from the hosting window.
"""
from __future__ import annotations
from PySide6.QtCore import Signal,Qt
from PySide6.QtWidgets import (QWidget,QVBoxLayout,QHBoxLayout,QLineEdit,QLabel,
    QPushButton,QGridLayout,QFrame)
from .live_round_codes import split_code,code_hint
from .live_extended import reconstruct
from .live_geo_client import GeoMapWidget
from .live_dx_profile import configured_grid
from .live_presentation import weather_pill_model, streak_badge_model

class LivePlayerPanel(QFrame):
    open_settings=Signal()
    transmit=Signal(str,str,bool)  # code, A-D OR 4-char grid, remember location

    def __init__(self,engine,parent=None):
        super().__init__(parent)
        self.engine=engine
        self.code=None
        self.choice=None
        self.game=None
        self.challenge=None
        self.feed_blocked=False
        self.distance_capable=False
        self.setObjectName('arcade-live-player')
        self.setStyleSheet('''QFrame#arcade-live-player{background:#141424;
            border:1px solid #4e376f;border-radius:15px;} QLabel{color:#EAF7FD}
            QLineEdit{background:#0d0d18;color:#F4FFFF;border:1px solid #65448d;
            border-radius:9px;padding:10px;font-size:20px;font-weight:bold}
            QPushButton{background:#1d1d32;color:#EAF9FD;border:1px solid #554071;
            border-radius:10px;padding:12px;font-size:16px;font-weight:750}
            QPushButton:checked{background:#352658;border:2px solid #46E7B6}
            QPushButton:disabled{color:#748D9D;background:#171725}
            QPushButton#send-answer{background:#00f5ff;color:#050509;border:2px solid #46E7B6;
            font-size:17px;font-weight:900}
            QPushButton#send-answer:disabled{background:#191927;color:#92AAB6;border-color:#30304a}
            QPushButton:focus,QLineEdit:focus{border:2px solid #FFD074}''')
        root=QVBoxLayout(self);root.setSpacing(9)
        header_row=QHBoxLayout();header_row.setSpacing(8)
        title=QLabel('🎮  YOUR GAME CONTROLLER')
        title.setStyleSheet('font-size:16px;font-weight:900;color:#46E7B6')
        header_row.addWidget(title,1)
        self.weather_pill=QLabel('')
        self.weather_pill.setObjectName('arcade-weather-pill')
        self.weather_pill.setVisible(False)
        header_row.addWidget(self.weather_pill)
        self.streak_badge=QLabel('')
        self.streak_badge.setObjectName('arcade-streak-badge')
        self.streak_badge.setVisible(False)
        header_row.addWidget(self.streak_badge)
        root.addLayout(header_row)
        line=QHBoxLayout();root.addLayout(line)
        self.input=QLineEdit();self.input.setObjectName('arcade-live-code')
        self.input.setAccessibleName('Game code');self.input.setPlaceholderText('Game code from the show')
        self.input.setMaxLength(9)
        self.input.returnPressed.connect(self.load)
        line.addWidget(self.input,1)
        self.load_button=QPushButton('Load game');self.load_button.clicked.connect(self.load)
        line.addWidget(self.load_button)
        self.heading=QLabel('Enter a game code, or join the selected show')
        self.heading.setStyleSheet('font-size:19px;font-weight:800')
        self.heading.setWordWrap(True)
        root.addWidget(self.heading)
        self.prompt=QLabel('Choose a show or load the announced game code.')
        self.prompt.setWordWrap(True)
        self.prompt.setStyleSheet('font-size:15px;color:#b9b9d1')
        root.addWidget(self.prompt)
        self.map_container=QWidget();geo_layout=QVBoxLayout(self.map_container)
        geo_layout.setContentsMargins(0,0,0,0)
        self.map=None
        root.addWidget(self.map_container)
        self.buttons=[]
        grid=QGridLayout();grid.setSpacing(9);root.addLayout(grid)
        for i,letter in enumerate('ABCD'):
            button=QPushButton(letter)
            button.setObjectName('arcade-answer-'+letter)
            button.setCheckable(True)
            button.clicked.connect(lambda _checked,l=letter:self.select(l))
            button.setMinimumHeight(57)
            grid.addWidget(button,i//2,i%2)
            self.buttons.append(button)
        self.grid_line=QWidget();grid_row=QHBoxLayout(self.grid_line)
        grid_row.setContentsMargins(0,0,0,0)
        self.grid_label=QLabel('Station grid not set')
        grid_row.addWidget(self.grid_label,1)
        self.grid_settings=QPushButton('Open station settings')
        self.grid_settings.clicked.connect(self.open_settings.emit)
        grid_row.addWidget(self.grid_settings)
        root.addWidget(self.grid_line)
        controls=QHBoxLayout();root.addLayout(controls)
        self.status=QLabel('Ready to choose · no RF sent')
        self.status.setWordWrap(True)
        self.status.setStyleSheet('color:#a7a7bf;font-size:13px')
        controls.addWidget(self.status,1)
        self.send=QPushButton('Transmit answer')
        self.send.setObjectName('send-answer')
        self.send.clicked.connect(self._send)
        controls.addWidget(self.send)
        self._show_inputs(False)

    def _show_inputs(self,dx):
        self.grid_line.setVisible(dx or bool(self.code and configured_grid(self.engine) and self.distance_capable))
        options=(self.challenge or {}).get('choices') or []
        for i,button in enumerate(self.buttons):
            button.setVisible(bool(self.code) and not dx and self.game!='qrp' and (not options or i<len(options)))
        if self.map:self.map.setVisible(not dx and self.game=='geography')
        self._ready()

    def load(self,code=None):
        if isinstance(code,bool) or code is None:code=self.input.text()
        code=str(code).strip().upper()
        try:
            short,descriptor=split_code(code)
            challenge=reconstruct(code) if descriptor is not None else None
            hint=code_hint(code)
        except ValueError as exc:
            self.code=None;self.choice=None;self.game=None;self.challenge=None
            self.heading.setText('Invalid game code')
            self.prompt.setText(str(exc))
            self.status.setText('Check the code and try again · no RF sent')
            self._show_inputs(False);return False
        self.distance_capable=False
        self.code=code;self.challenge=challenge;self.game=hint['game_key'];self.choice=None
        self.distance_capable=True
        self.input.setText(code)
        self.heading.setText(hint['title']+'  ·  '+short)
        if self.game=='qrp':
            challenge=challenge or {'prompt':'Lowest successfully decoded SNR wins.','choices':['Check in']}
            self.challenge=challenge
        if self.game=='barricade':
            from .live_progression import team_for,ACTIONS
            team=team_for(getattr(self.engine,'callsign',''))
            self.heading.setText(hint['title']+' · '+str(team or 'No team')+' · '+short)
            challenge=challenge or {'prompt':'Choose one move for your team.','choices':list(ACTIONS)}
            self.challenge=challenge
        if challenge:
            self.prompt.setText(challenge.get('prompt') or 'Select your answer')
        else:
            self.prompt.setText('Choose A–D using the stream or net controller announcement. '
                                'The short code does not include the question text.')
        if self.map:
            self.map.setParent(None);self.map.deleteLater();self.map=None
        if self.game=='geography':
            self.map=GeoMapWidget(short,self.select)
            self.map.setMinimumSize(360,180)
            self.map.setMaximumHeight(210)
            self.map_container.layout().addWidget(self.map)
        choices=challenge.get('choices',[]) if challenge else []
        for i,button in enumerate(self.buttons):
            label='ABCD'[i]
            button.setText(label+' · '+str(choices[i]) if i<len(choices) else label)
            button.setChecked(False)
        if self.game=='dx_checkin':
            self.send.setText('Transmit DX check-in')
        elif self.game=='qrp':self.choice='A';self.send.setText('Transmit QRP check-in')
        else:self.send.setText('Transmit '+('vote' if hint['activity']=='vote' else 'answer'))
        self.status.setText('Transmit your configured station grid' if self.game=='dx_checkin' else 'Ready to transmit QRP check-in' if self.game=='qrp' else 'Choose an answer, then transmit')
        self._show_inputs(self.game=='dx_checkin')
        return True

    def update_live_status(self, data):
        pill = weather_pill_model(data)
        if pill:
            styles = {
                'normal': 'background:#1e293b;color:#cbd5e1;border:1px solid #475569;',
                'storm': 'background:#451a03;color:#fbbf24;border:1px solid #f59e0b;',
                'flare': 'background:#450a0a;color:#f87171;border:1px solid #ef4444;',
                'flux': 'background:#064e3b;color:#34d399;border:1px solid #10b981;',
                'quiet': 'background:#0c253d;color:#60a5fa;border:1px solid #3b82f6;',
            }
            self.weather_pill.setText(pill['text'])
            self.weather_pill.setStyleSheet(
                f"border-radius:12px;padding:3px 10px;font-size:11px;font-weight:800;{styles.get(pill['theme'], styles['normal'])}"
            )
            self.weather_pill.setVisible(True)
        else:
            self.weather_pill.setVisible(False)
        streak = streak_badge_model(data, getattr(self.engine, 'callsign', None))
        if streak:
            self.streak_badge.setText(streak['text'])
            self.streak_badge.setStyleSheet(
                'background:#312e81;color:#fde047;border:1px solid #eab308;'
                'border-radius:12px;padding:3px 10px;font-size:11px;font-weight:900;'
            )
            self.streak_badge.setVisible(True)
        else:
            self.streak_badge.setVisible(False)

    def apply_cue(self,cue):
        if not cue:return
        self.update_live_status(cue)
        self.distance_capable=bool(cue.get("distance_scoring") or self.game=="qrp")
        self.grid_line.setVisible(self.game=='dx_checkin' or bool(configured_grid(self.engine) and self.distance_capable))
        if cue.get('prompt'):self.prompt.setText(str(cue['prompt']))
        options=cue.get('options') or []
        if options and self.game not in ('dx_checkin','qrp'):
            for i,button in enumerate(self.buttons):
                button.setVisible(i<len(options))
                if i<len(options):button.setText('ABCD'[i]+' · '+str(options[i]))
            if self.choice and self.choice not in 'ABCD'[:len(options)]:self.choice=None
        self._ready()

    def select(self,letter):
        if letter not in 'ABCD' or not self.code or self.game=='dx_checkin':return
        self.choice=letter
        for i,button in enumerate(self.buttons):button.setChecked('ABCD'[i]==letter)
        if self.map:
            self.map.selected=letter;self.map.update()
        self.status.setText('Selected '+letter+' · ready to transmit')
        self._ready()

    def _ready(self,*_):
        ok=bool(self.code and (self.choice in 'ABCD' if self.choice else False))
        grid=configured_grid(self.engine)
        self.grid_label.setText('Station grid · '+grid if grid else 'Set your station locator in Settings to check in')
        self.grid_settings.setVisible(self.game=='dx_checkin' and not grid)
        if self.game=='dx_checkin':ok=bool(self.code and grid)
        self.send.setEnabled(ok and not self.feed_blocked and self.engine.tx_enabled and not self.engine.observer_mode)

    def _send(self):
        if not self.send.isEnabled() or not self.code:return
        choice=self.choice
        if self.game=='dx_checkin':
            choice=configured_grid(self.engine)
        if not choice:return
        self.transmit.emit(self.code,choice,False)

    def sent(self,ok=True):
        if ok:
            detail='Check-in' if self.game in ('qrp','dx_checkin') else 'Choice '+str(self.choice)
            self.status.setText(detail+' requested · watch the stream for your callsign')
