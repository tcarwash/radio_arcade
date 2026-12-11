"""One-screen standalone host setup with editable Live timing presets."""
from __future__ import annotations

from PySide6.QtWidgets import (QComboBox,QDialog,QDialogButtonBox,QFormLayout,
    QHBoxLayout,QLabel,QLineEdit,QSpinBox,QVBoxLayout,QWidget)

from .live_games import GAMES
from .live_presets import PRESETS, DEFAULT_PRESET, LEGACY_TIMING
from .live_propagation import OVERRIDE_PRESETS


class LiveHostSetupDialog(QDialog):
    def __init__(self,parent=None):
        super().__init__(parent)
        self.setWindowTitle('Radio Arcade · Host Arcade Live')
        self.resize(650,565)
        self.setStyleSheet('''
            QDialog{background:#141424;color:#ECF9FC}
            QLabel{color:#D7E9F5;font-size:13px}
            QComboBox,QSpinBox,QLineEdit{background:#0d0d18;color:#F1FBFD;
                border:1px solid #456879;border-radius:8px;padding:8px;font-size:14px}
            QPushButton{background:#1d1d32;color:#F1FBFD;border:1px solid #65448d;
                border-radius:9px;padding:10px 19px;font-weight:bold}
            QPushButton:hover{background:#352658}
        ''')
        root=QVBoxLayout(self)
        root.setSpacing(14)
        title=QLabel('HOST ARCADE LIVE')
        title.setStyleSheet('font-size:24px;font-weight:900;color:#46E7B6')
        root.addWidget(title)
        subtitle=QLabel('Choose how long players can answer while the SDRs rotate. All timings are editable.')
        subtitle.setWordWrap(True);root.addWidget(subtitle)
        form=QFormLayout();form.setVerticalSpacing(13);root.addLayout(form)
        self.mode=QComboBox()
        for key,label in [('fixed','One game · scheduled'),('party','Automated party · game and band voting'),
                          ('manual','Live net controller')]:self.mode.addItem(label,key)
        self.mode.setCurrentIndex(1)
        form.addRow('Host mode',self.mode)
        self.game=QComboBox()
        for key,item in GAMES.items():self.game.addItem(item[0],key)
        form.addRow('First game',self.game)
        self.preset=QComboBox()
        for key,option in PRESETS.items():self.preset.addItem(option.label,key)
        self.preset.addItem('Custom / legacy pace','custom')
        self.preset.setCurrentIndex(list(PRESETS).index(DEFAULT_PRESET))
        form.addRow('Pacing preset',self.preset)
        self.description=QLabel()
        self.description.setWordWrap(True)
        self.description.setStyleSheet('color:#91BED0;font-size:13px')
        form.addRow('',self.description)
        self.round=self._spin(1440,' min')
        form.addRow('Answer window',self.round)
        self.vote=self._spin(1440,' min')
        form.addRow('Voting window',self.vote)
        self.reveal=self._spin(3600,' sec')
        form.addRow('Reveal / transition',self.reveal)
        self.duration=self._spin(10080,' min',zero=True)
        form.addRow('Entire event (0 = ongoing)',self.duration)
        self.bands=QLineEdit()
        self.bands.setPlaceholderText('Optional: 40m, 20m, 2m')
        form.addRow('Band ballot choices',self.bands)
        self.prop_override=QComboBox()
        for key,(label,_) in OVERRIDE_PRESETS.items():
            self.prop_override.addItem(label,key)
        form.addRow('Band Weather Override',self.prop_override)
        self.note=QLabel('No RF is transmitted by the receive-only host. Presets do not change SDR schedules.')
        self.note.setWordWrap(True)
        self.note.setStyleSheet('color:#92B1C7')
        root.addWidget(self.note)
        buttons=QDialogButtonBox(QDialogButtonBox.StandardButton.Ok|QDialogButtonBox.StandardButton.Cancel)
        buttons.button(QDialogButtonBox.StandardButton.Ok).setText('Start hosting')
        buttons.accepted.connect(self.accept);buttons.rejected.connect(self.reject)
        root.addWidget(buttons)
        self.preset.currentIndexChanged.connect(self._apply_preset)
        self._apply_preset()

    @staticmethod
    def _spin(limit,suffix,zero=False):
        widget=QSpinBox()
        widget.setRange(0 if zero else 1,limit)
        widget.setSuffix(suffix)
        return widget

    def _apply_preset(self):
        key=self.preset.currentData()
        if key in PRESETS:
            option=PRESETS[key]
            values=(option.round_minutes,option.vote_minutes,option.reveal_seconds)
            self.description.setText(option.description+
                ('\n24 hours applies to each question, not the event deadline.' if key=='global' else ''))
        else:
            values=(LEGACY_TIMING['round_minutes'],LEGACY_TIMING['vote_minutes'],
                    LEGACY_TIMING['reveal_seconds'])
            self.description.setText('Enter your own durations; old 60m/10m/90s pace is the starting point.')
        for field,value in zip((self.round,self.vote,self.reveal),values):field.setValue(value)

    def config(self):
        return dict(preset=self.preset.currentData(),minutes=self.round.value(),
                    vote_minutes=self.vote.value(),reveal_seconds=self.reveal.value(),
                    duration_minutes=self.duration.value() or None,
                    mode=self.mode.currentData(),game=self.game.currentData(),
                    bands=[b.strip() for b in self.bands.text().split(',') if b.strip()],
                    prop_override=self.prop_override.currentData())
