"""Offline, RF-silent A-D geography chooser for the standalone desktop."""
from __future__ import annotations
from PySide6.QtCore import QRectF, Qt
from PySide6.QtWidgets import QDialog,QVBoxLayout,QHBoxLayout,QWidget,QLabel,QPushButton

from .live_geo_map import marker_from_xy, paint_geo_map
from .live_geography import mode_for_code, map_points


class GeoMapWidget(QWidget):
    def __init__(self,code,change,parent=None,*,show_grey_line=False):
        super().__init__(parent)
        self.code=code
        self.markers=map_points(code)
        self.change=change
        self.selected=None
        self.show_grey_line=show_grey_line
        self.setMinimumSize(550,270)
        self.setStyleSheet('background:#071b2c')
        self.setToolTip('Click one of the A-D location markers to choose an answer; no RF is transmitted')

    def _rect(self):
        return QRectF(18,14,max(1,self.width()-36),max(1,self.height()-28))

    def paintEvent(self,event):
        from PySide6.QtGui import QPainter
        painter=QPainter(self)
        painter.fillRect(self.rect(),Qt.GlobalColor.transparent)
        paint_geo_map(painter,self._rect(),self.markers,selected=self.selected,show_grey_line=self.show_grey_line)
        painter.end()

    def mousePressEvent(self,event):
        if event.button()!=Qt.MouseButton.LeftButton:return
        choice=marker_from_xy(event.position().x(),event.position().y(),self._rect(),self.markers)
        if choice:self.change(choice)


class GeoChoicesDialog(QDialog):
    """Input is local; the caller sends exactly one A-D packet on acceptance."""
    def __init__(self,code,parent=None,prompt=None):
        super().__init__(parent)
        self.code=code
        self.choice=None
        self.setWindowTitle('Globus Geography · '+code)
        self.resize(860,560)
        self.setStyleSheet('QDialog{background:#0A1C2C;color:#E8FAFC;} QLabel{color:#E8FAFC;} QPushButton{background:#173A4E;color:#E8FAFC;border:1px solid #447084;border-radius:9px;padding:11px;} QPushButton:checked{background:#1D6757;border:2px solid #46E7B6;}')
        root=QVBoxLayout(self)
        name='CALLSIGN PREFIX' if mode_for_code(code)=='prefix' else 'COUNTRY NAME'
        title=QLabel(f'🌍  GLOBUS GEOGRAPHY  ·  {code}')
        title.setStyleSheet('font-size:23px;font-weight:bold;color:#46E7B6')
        root.addWidget(title)
        sub=QLabel(prompt or f'Find the {name} announced by the stream or net controller. Pick a map marker.')
        sub.setWordWrap(True)
        sub.setStyleSheet('font-size:15px')
        root.addWidget(sub)
        self.map=GeoMapWidget(code,self.select)
        root.addWidget(self.map,stretch=1)
        controls=QHBoxLayout();root.addLayout(controls)
        self.buttons=[]
        for letter in 'ABCD':
            button=QPushButton(letter)
            button.setCheckable(True)
            button.setStyleSheet('QPushButton{font-size:19px;font-weight:bold;background:#18374A;padding:12px;} QPushButton:checked{background:#1D6757;border:2px solid #46E7B6;}')
            button.clicked.connect(lambda _checked,answer=letter:self.select(answer))
            controls.addWidget(button)
            self.buttons.append(button)
        actions=QHBoxLayout();root.addLayout(actions)
        self.status=QLabel('Select one of the four locations · no transmission until confirmed')
        self.status.setWordWrap(True)
        actions.addWidget(self.status,stretch=1)
        cancel=QPushButton('Cancel');cancel.clicked.connect(self.reject);actions.addWidget(cancel)
        self.send=QPushButton('Transmit answer');self.send.setEnabled(False)
        self.send.clicked.connect(self.accept);actions.addWidget(self.send)

    def select(self,letter):
        if letter not in 'ABCD':return
        self.choice=letter
        self.map.selected=letter
        self.map.update()
        for button in self.buttons:
            button.setChecked(button.text()==letter)
        self.status.setText(f'Marker {letter} selected. Transmit only when ready.')
        self.send.setEnabled(True)


def show_live_geo_choices(parent,code,prompt=None):
    dialog=GeoChoicesDialog(code,parent,prompt=prompt)
    if dialog.exec()!=QDialog.DialogCode.Accepted:return None
    return dialog.choice
