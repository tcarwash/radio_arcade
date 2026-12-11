"""Native desktop client for the headless Radio Arcade engine."""

from __future__ import annotations

import argparse
from functools import partial
import html
from math import cos, sin
from pathlib import Path
import sys
import time
from typing import Callable

from PySide6.QtCore import QObject, QPoint, QPointF, QEasingCurve, QMimeData, QRectF, QRunnable, QSettings, QSize, Qt, QThread, QThreadPool, QTimer, QVariantAnimation, Signal, Slot
from PySide6.QtGui import QBrush, QColor, QFont, QLinearGradient, QPainter, QPainterPath, QRadialGradient, QPen, QPixmap, QPolygonF, QKeySequence, QShortcut, QDrag
from PySide6.QtWidgets import (QApplication, QCheckBox, QComboBox, QDialog, QFormLayout, QFrame,
    QGridLayout, QFileDialog, QGraphicsScene, QGraphicsView, QBoxLayout, QHBoxLayout, QLabel, QLineEdit, QListWidget, QListWidgetItem,
    QMainWindow, QMenu, QMessageBox, QProgressBar, QPushButton, QScrollArea, QSizePolicy, QSpinBox,
    QSlider, QSplitter, QStackedWidget, QStyle, QSystemTrayIcon, QTabWidget, QVBoxLayout, QWidget)

from .presentation import CompletionTracker, scoreboard, table_feedback
from .match_history import match_history
from .game_guides import guide_for
from .desktop_move_effects import MoveRipple
from datetime import datetime
from .wire import Kind
from .fleet_setup import CLASSIC_NAMES, FleetDraft
from .word_draft import preview_word, positions, append_rack_tile, used_tiles, drop_rack_tile
import random
from .desktop_results import Scoreboard, ResultDialog
from .scorched_navigation import BattleMapScroll, ScorchedMinimap
from .service import ArcadeService, EngineEvent, station_name
from .settings import Settings
from .store import SessionStore
from .transport_factory import create_service, group_name
from .games.scrabble import make_exchange, make_placement
from .games.base import builtin_registry
from .dx_cluster import build_spot, post_spot
from .games.scorched_earth import _trace_shot, _wind, pack_shot


class ChatListWidget(QListWidget):
    resized = Signal()

    def resizeEvent(self, event):
        super().resizeEvent(event)
        self.resized.emit()


GAME_GLYPHS = {
    "tic-tac-toe": "✕○",
    "connect-four": "●四",
    "battleship": "⚓",
    "battleship-classic": "⚓",
    "sea-warfare": "⚔",
    "scorched-earth": "💥",
    "hexxagon": "⬡",
    "signal-siege": "▤",
    "open-word-tiles": "🔠",
    "nim": "◆",
    "pico8-cartridge": "👾",
    "external-game": "🕹",
    "wayfarer": "⌁",
    "poker": "♠",
    "dots-and-boxes": "▦",
    "uno": "🃏",
    "world-conquest": "🌍",
}


def game_glyph(game_name: str) -> str:
    key = game_name.lower().replace(" ", "-").replace("·", "-")
    for k, v in GAME_GLYPHS.items():
        if k in key:
            return v
    return "◈"


def _style_naval_button(button: QPushButton, value: int | str, enabled: bool = True,
                        cell_size: int = 28):
    button.setFixedSize(cell_size, cell_size)
    val = str(value).strip()
    if val == "■":
        button.setStyleSheet("""
            QPushButton {
                background: qlineargradient(x1:0, y1:0, x2:0, y2:1, stop:0 #1a3c4d, stop:1 #0c202b);
                color: #38bdf8;
                border: 1px solid #38bdf8;
                border-radius: 4px;
                font-size: 13px;
                font-weight: 900;
            }
        """)
    elif val in ("✕", "×", "2"):
        button.setStyleSheet("""
            QPushButton {
                background: qlineargradient(x1:0, y1:0, x2:0, y2:1, stop:0 #4c0519, stop:1 #27030c);
                color: #ff4757;
                border: 1px solid #f43f5e;
                border-radius: 4px;
                font-size: 14px;
                font-weight: 900;
            }
        """)
    elif val in ("·", "○", "1"):
        button.setStyleSheet("""
            QPushButton {
                background: #07121d;
                color: #ffffff;
                border: 1px solid #66798a;
                border-radius: 4px;
                font-size: 18px;
                font-weight: 900;
            }
        """)
    elif val.startswith("S") or (isinstance(value, int) and value >= 3):
        button.setStyleSheet("""
            QPushButton {
                background: qlineargradient(x1:0, y1:0, x2:0, y2:1, stop:0 #451a03, stop:1 #220d01);
                color: #fbbf24;
                border: 1px solid #f59e0b;
                border-radius: 4px;
                font-size: 10px;
                font-weight: 800;
            }
        """)
    elif enabled:
        button.setStyleSheet("""
            QPushButton {
                background: #0a1926;
                color: #1e3d54;
                border: 1px solid rgba(0, 245, 196, 0.18);
                border-radius: 4px;
                font-weight: bold;
                font-size: 11px;
            }
            QPushButton:hover {
                background: #11384e;
                border: 1px solid #00f5c4;
                color: #00f5c4;
            }
            QPushButton:pressed {
                background: #00f5c4;
                color: #02201d;
            }
        """)
    else:
        button.setStyleSheet("""
            QPushButton {
                background: #06111b;
                color: #152738;
                border: 1px solid rgba(255, 255, 255, 0.04);
                border-radius: 4px;
                font-size: 11px;
            }
        """)


class WordRackTile(QPushButton):
    """Click to append or drag a local rack slot onto the board."""
    def __init__(self, slot, parent=None):
        super().__init__(parent)
        self.slot = slot
        self._origin = QPoint()

    def mousePressEvent(self,event):
        self._origin=event.position().toPoint()
        super().mousePressEvent(event)

    def mouseMoveEvent(self,event):
        if (self.isEnabled() and event.buttons() & Qt.MouseButton.LeftButton and
                (event.position().toPoint()-self._origin).manhattanLength() >= QApplication.startDragDistance()):
            drag=QDrag(self)
            mime=QMimeData();mime.setData("application/x-radio-arcade-rack",str(self.slot).encode())
            drag.setMimeData(mime);drag.setPixmap(self.grab())
            self.setDown(False)
            drag.exec(Qt.DropAction.CopyAction)
            return
        super().mouseMoveEvent(event)


class WordBoardCell(QPushButton):
    dropped=Signal(int,int)

    def __init__(self,index,parent=None):
        super().__init__(parent)
        self.index=index
        self.setAcceptDrops(True)

    def dragEnterEvent(self,event):
        if self.isEnabled() and event.mimeData().hasFormat("application/x-radio-arcade-rack"):
            event.acceptProposedAction()

    def dragMoveEvent(self,event):
        if self.isEnabled() and event.mimeData().hasFormat("application/x-radio-arcade-rack"):
            event.acceptProposedAction()

    def dropEvent(self,event):
        if not self.isEnabled() or not event.mimeData().hasFormat("application/x-radio-arcade-rack"):
            return
        try: slot=int(bytes(event.mimeData().data("application/x-radio-arcade-rack")))
        except ValueError:return
        if 0<=slot<7:
            self.dropped.emit(slot,self.index);event.acceptProposedAction()


class FleetPlacementCell(QPushButton):
    """Hover and keyboard focus both preview the candidate footprint."""
    hovered = Signal(int)
    departed = Signal()

    def __init__(self, cell):
        super().__init__()
        self.cell = cell
        self.setObjectName(f"fleetCell{cell}")
        self.setAccessibleName(f"{chr(65 + cell % 10)}{cell // 10 + 1}")

    def enterEvent(self, event):
        self.hovered.emit(self.cell)
        super().enterEvent(event)

    def leaveEvent(self, event):
        self.departed.emit()
        super().leaveEvent(event)

    def focusInEvent(self, event):
        super().focusInEvent(event)
        self.hovered.emit(self.cell)

    def focusOutEvent(self, event):
        super().focusOutEvent(event)
        self.departed.emit()




_NAVAL_SPRITES = ("carrier", "hull", "cruiser", "destroyer", "submarine", "patrol")


def _draw_naval_fleet(grid, fleet, cell_size, spacing, *, classic=False):
    """Layer the existing naval artwork above cells, below shot markers."""
    assets = Path(__file__).with_name("web_assets")
    for index, ship in enumerate(fleet or []):
        if not ship:
            continue
        ship = sorted(ship)
        row, col = divmod(ship[0], 10)
        vertical = len(ship) > 1 and ship[1] - ship[0] == 10
        sprite_id = 5 if classic and index == 4 else index
        name = f"battleship-{_NAVAL_SPRITES[sprite_id]}" + ("" if vertical else "-horizontal") + ".png"
        sprite = QPixmap(str(assets / name))
        if sprite.isNull():
            continue
        length = len(ship)
        span = length * cell_size + (length - 1) * spacing
        width, height = (cell_size, span) if vertical else (span, cell_size)
        image = QLabel()
        image.setObjectName("navalShipSprite")
        image.setProperty("spriteName", name)
        image.setFixedSize(width, height)
        image.setAttribute(Qt.WidgetAttribute.WA_TransparentForMouseEvents)
        image.setStyleSheet("background:transparent;border:none")
        image.setAlignment(Qt.AlignmentFlag.AlignCenter)
        image.setPixmap(sprite.scaled(width, height, Qt.AspectRatioMode.IgnoreAspectRatio,
                                      Qt.TransformationMode.SmoothTransformation))
        grid.addWidget(image, row + 1, col + 1, length if vertical else 1,
                       1 if vertical else length)
        image.raise_()


def _naval_shot_overlay(grid, cell, mark, *, color):
    label = QLabel(mark)
    label.setObjectName("navalShotMarker")
    label.setProperty("shotCell", cell)
    label.setAlignment(Qt.AlignmentFlag.AlignCenter)
    label.setAttribute(Qt.WidgetAttribute.WA_TransparentForMouseEvents)
    label.setStyleSheet(f"color:{color};font-size:17px;font-weight:900;"
                        "background:rgba(5,15,25,150);border:none;border-radius:4px")
    grid.addWidget(label, cell // 10 + 1, cell % 10 + 1)
    label.raise_()


def _add_radar_coordinates(grid: QGridLayout, cell_size: int = 28, responsive: bool = False):
    corner = QLabel("⌖")
    corner.setAlignment(Qt.AlignmentFlag.AlignCenter)
    corner.setStyleSheet("color: #00f5c4; font-size: 11px; font-weight: 800;")
    grid.addWidget(corner, 0, 0)
    for c in range(10):
        lbl = QLabel(chr(65 + c))
        lbl.setAlignment(Qt.AlignmentFlag.AlignCenter)
        lbl.setFixedSize(cell_size, max(12, cell_size - 8))
        if responsive: lbl.setProperty("radarColumn", True)
        lbl.setStyleSheet("color: #486581; font-size: 9px; font-weight: 800; font-family: monospace;")
        grid.addWidget(lbl, 0, c + 1)
    for r in range(10):
        lbl = QLabel(str(r + 1))
        lbl.setAlignment(Qt.AlignmentFlag.AlignCenter)
        lbl.setFixedSize(max(12, cell_size - 8), cell_size)
        if responsive: lbl.setProperty("radarRow", True)
        lbl.setStyleSheet("color: #486581; font-size: 9px; font-weight: 800; font-family: monospace;")
        grid.addWidget(lbl, r + 1, 0)


class SessionListCard(QWidget):
    """Compact, scannable summary for one saved async game table."""

    def __init__(self, game: str, status: str, opponent: str, stations: int,
                 activity: str, unread: int = 0, status_kind: str = "neutral"):
        super().__init__()
        self.setObjectName("sessionCardWidget")
        self.setAttribute(Qt.WidgetAttribute.WA_StyledBackground, True)
        self.setToolTip(f"{game}\n{opponent} · {stations} stations\n{status}\n{activity}" +
                        (f"\n{unread} unread messages" if unread else ""))
        main_layout = QHBoxLayout(self)
        main_layout.setContentsMargins(8, 7, 8, 7)
        main_layout.setSpacing(10)

        glyph = QLabel(game_glyph(game))
        glyph.setObjectName("sessionGlyphIcon")
        glyph.setAlignment(Qt.AlignmentFlag.AlignCenter)
        glyph.setFixedSize(38, 38)
        main_layout.addWidget(glyph, 0, Qt.AlignmentFlag.AlignVCenter)

        layout = QVBoxLayout()
        layout.setContentsMargins(0, 0, 0, 0)
        layout.setSpacing(2)
        head = QHBoxLayout()
        head.setContentsMargins(0, 0, 0, 0)
        head.setSpacing(6)
        title = QLabel(game)
        title.setObjectName("sessionGameTitle")
        title.setMinimumWidth(0)
        title.setWordWrap(True)
        title.setSizePolicy(QSizePolicy.Policy.Ignored, QSizePolicy.Policy.Preferred)
        title.setTextInteractionFlags(Qt.TextInteractionFlag.NoTextInteraction)
        badge = QLabel(status.upper())
        badge.setObjectName("sessionStatusBadge")
        badge.setProperty("kind", status_kind)
        badge.setAlignment(Qt.AlignmentFlag.AlignRight | Qt.AlignmentFlag.AlignVCenter)
        head.addWidget(title, 1)
        players = QLabel(f"{opponent}  ·  {stations} station{'s' if stations != 1 else ''}" +
                         (f"  ·  {unread} unread" if unread else ""))
        players.setObjectName("sessionPlayersLine")
        players.setTextInteractionFlags(Qt.TextInteractionFlag.NoTextInteraction)
        last = QLabel(activity)
        last.setObjectName("sessionActivityLine")
        last.setTextInteractionFlags(Qt.TextInteractionFlag.NoTextInteraction)
        players.setMinimumWidth(0)
        players.setSizePolicy(QSizePolicy.Policy.Ignored, QSizePolicy.Policy.Fixed)
        last.setMinimumWidth(0)
        last.setSizePolicy(QSizePolicy.Policy.Ignored, QSizePolicy.Policy.Fixed)
        layout.addLayout(head)
        layout.addWidget(players)
        status_row = QHBoxLayout(); status_row.addWidget(badge); status_row.addStretch(1)
        layout.addLayout(status_row)
        layout.addWidget(last)
        main_layout.addLayout(layout, 1)
        self.setMinimumHeight(90)


GAME_DESCRIPTIONS = {
    "tic-tac-toe": ("Quick play", "Make a line of three before your opponent."),
    "nim": ("Strategy", "Take stones from one pile and outthink your opponent."),
    "open-word-tiles": ("Word game", "Build words and claim premium squares."),
    "connect-four": ("Quick play", "Drop discs and connect four in a row."),
    "scorched-earth": ("Artillery", "Aim, adjust power and take out enemy tanks."),
    "hexxagon": ("Strategy", "Clone, jump and capture neighboring pieces."),
    "battleship-classic": ("Naval strategy", "Place your fleet and hunt enemy ships."),
    "sea-warfare": ("Tactical strategy", "Command a fleet with sonar, salvos and mines."),
    "signal-siege": ("Experimental co-op", "Build a deck and survive interference waves."),
    "uno": ("Card game", "Bright color-matching cards. Choose Wild colors, draw or play; opponents stay face-down."),
    "poker": ("Card game", "Pick Draw, Texas Holdem or Omaha. Only your cards appear face-up."),
}


def player_count_label(game):
    return f"{game.min_players} players" if game.min_players == game.max_players else f"{game.min_players}–{game.max_players} players"


class GameLibrary(QWidget):
    """Browsable catalog; all cards use the registered game and client filters."""
    def __init__(self, catalog, practice, activate, enabled=True, parent=None):
        super().__init__(parent)
        self.setObjectName("gameLibrary")
        self.setAttribute(Qt.WidgetAttribute.WA_StyledBackground, True)
        layout = QVBoxLayout(self); layout.setContentsMargins(8, 8, 8, 8); layout.setSpacing(8)
        title = QLabel("Explore the arcade"); title.setObjectName("gameTitle")
        layout.addWidget(title)
        subtitle = QLabel("Pick a game to play against the computer — no radio needed." if practice else
                          "Pick a game, then choose how to invite other stations." if enabled else
                          "Observe received tables from the Games panel. Change play mode in Settings to start a game.")
        subtitle.setWordWrap(True); subtitle.setObjectName("muted"); layout.addWidget(subtitle)
        self.cards = []
        self.grid = QGridLayout(); self.grid.setSpacing(9); layout.addLayout(self.grid)
        for game in catalog:
            category, description = GAME_DESCRIPTIONS.get(game.key, ("Game", "Open a table for this game."))
            card = QFrame(); card.setObjectName("libraryCard")
            card.setAttribute(Qt.WidgetAttribute.WA_StyledBackground, True)
            card.setSizePolicy(QSizePolicy.Policy.Expanding, QSizePolicy.Policy.Preferred)
            col = QVBoxLayout(card); col.setContentsMargins(10, 9, 10, 9); col.setSpacing(5)
            heading = QLabel(f"{game_glyph(game.key)}  {game.name}"); heading.setObjectName("cardTitle")
            heading.setStyleSheet("font-size:15px;font-weight:700;"); heading.setWordWrap(True)
            head = QHBoxLayout(); head.addWidget(heading, 1)
            art = {"scorched-earth": "tank-teal.png", "battleship-classic": "battleship-hull-horizontal.png",
                   "sea-warfare": "battleship-carrier-horizontal.png"}.get(game.key)
            if art:
                thumbnail = QLabel(); thumbnail.setFixedSize(62, 28)
                thumbnail.setPixmap(QPixmap(str(Path(__file__).with_name("web_assets") / art)).scaled(
                    62, 28, Qt.AspectRatioMode.KeepAspectRatio, Qt.TransformationMode.SmoothTransformation))
                thumbnail.setAlignment(Qt.AlignmentFlag.AlignCenter)
                head.addWidget(thumbnail)
            col.addLayout(head)
            meta = QLabel(f"{category} · {player_count_label(game)}"); meta.setObjectName("muted")
            meta.setWordWrap(True); col.addWidget(meta)
            desc = QLabel(description); desc.setWordWrap(True); col.addWidget(desc)
            col.addStretch(1)
            button = QPushButton("Play vs computer" if practice else "Select game")
            button.setObjectName("libraryPlayButton"); button.setProperty("gameKey", game.key)
            button.setEnabled(enabled); button.clicked.connect(lambda _=False, key=game.key: activate(key))
            col.addWidget(button)
            rules=QPushButton("How to play")
            rules.setObjectName("libraryRulesButton")
            rules.clicked.connect(lambda _=False, g=game: show_guide(self,g.key,g.name))
            col.addWidget(rules)
            self.cards.append(card)
        self._columns = 0; self._reflow(2)
        layout.addStretch(1)

    def _reflow(self, columns):
        if columns == self._columns:
            return
        self._columns = columns
        for card in self.cards:
            self.grid.removeWidget(card)
        for i, card in enumerate(self.cards):
            self.grid.addWidget(card, i // columns, i % columns)
        for c in range(2):
            self.grid.setColumnStretch(c, int(c < columns))

    def resizeEvent(self, event):
        super().resizeEvent(event)
        self._reflow(1 if self.width() < 470 else 2)


def themed_scroll_dialog(parent, title, width=660, height=600):
    dialog=QDialog(parent);dialog.setObjectName("arcadeInfoDialog");dialog.setWindowTitle(title)
    dialog.resize(max(280,min(width,parent.width()-12)),max(260,min(height,parent.height()-12)))
    layout=QVBoxLayout(dialog);layout.setContentsMargins(14,14,14,14)
    scroll=QScrollArea();scroll.setObjectName("arcadeInfoScroll")
    scroll.viewport().setObjectName("arcadeInfoViewport")
    scroll.setFrameShape(QFrame.Shape.NoFrame);scroll.setWidgetResizable(True)
    host=QWidget();host.setObjectName("arcadeInfoHost");host.setAttribute(Qt.WidgetAttribute.WA_StyledBackground,True)
    body=QVBoxLayout(host);body.setSpacing(10);scroll.setWidget(host);layout.addWidget(scroll,1)
    close=QPushButton("Close");close.clicked.connect(dialog.accept);layout.addWidget(close)
    return dialog,scroll,body


def info_label(value, name="", wrap=True):
    label=QLabel(str(value));label.setTextFormat(Qt.TextFormat.PlainText)
    label.setObjectName(name);label.setWordWrap(wrap)
    return label


def show_guide(parent,key,name):
    dialog,_,body=themed_scroll_dialog(parent,"How to play · "+name,540,430)
    body.addWidget(info_label(name,"gameTitle"))
    for i,step in enumerate(guide_for(key),1):
        body.addWidget(info_label(f"{i}. {step}"))
    body.addStretch(1);dialog.exec()


class CreateTableDialog(QDialog):
    """Confirm the RF table type and destination before creating or inviting."""
    def __init__(self, game, settings, parent=None):
        super().__init__(parent)
        self.setWindowTitle("Create a table")
        self.setObjectName("createTableDialog")
        self.game = game
        self.settings = settings
        self.peer = None
        self.hosted = False
        self.resize(min(480, parent.width() - 16) if parent else 480, 350)
        box = QVBoxLayout(self); box.setContentsMargins(18, 16, 18, 16); box.setSpacing(10)
        title = QLabel(f"New {game.name} table"); title.setObjectName("dialogTitle"); title.setWordWrap(True); box.addWidget(title)
        category, description = GAME_DESCRIPTIONS.get(game.key, ("Game", "Start a shared game."))
        intro = QLabel(f"{category} · {player_count_label(game)}\n{description}")
        intro.setWordWrap(True); intro.setObjectName("muted"); box.addWidget(intro)
        self.poker_variant = None
        self.poker_hands = None
        self.world_rules = None
        if game.key == "world-conquest":
            box.addWidget(QLabel("World Conquest rules"))
            self.world_rules=QComboBox()
            self.world_rules.addItem("Quick Conquest · original compact rules", "quick")
            self.world_rules.addItem("Classic seeded · Risk cards, occupation, army budgets", "classic")
            box.addWidget(self.world_rules)
        if game.key == "poker":
            box.addWidget(QLabel("Poker variant"))
            self.poker_variant = QComboBox()
            for label, variant in (("Five-card Draw", "draw"), ("Texas Hold'em", "holdem"), ("Omaha", "omaha")):
                self.poker_variant.addItem(label, variant)
            box.addWidget(self.poker_variant)
            box.addWidget(QLabel("Match length"))
            self.poker_hands = QComboBox()
            for label, count in (("5 hands",5),("10 hands",10),
                                 ("Unlimited · until a player is out of chips",0),
                                 ("Quick hand · Draw only",1)):
                self.poker_hands.addItem(label, count)
            box.addWidget(self.poker_hands)
            self.poker_variant.currentIndexChanged.connect(self._poker_variant_changed)
        box.addWidget(QLabel("How do you want others to join?"))
        self.mode = QComboBox()
        self.mode.addItem("Invite a station directly", "direct")
        if settings.transport == "broadcast":
            self.mode.addItem("Open table · let stations discover and join", "hosted")
        box.addWidget(self.mode)
        self.peer_label = QLabel("Opponent callsign (optional)"); box.addWidget(self.peer_label)
        self.peer_input = QLineEdit(); self.peer_input.setPlaceholderText("e.g. N0CALL"); box.addWidget(self.peer_input)
        self.hint = QLabel(); self.hint.setWordWrap(True); self.hint.setObjectName("muted"); box.addWidget(self.hint)
        notice = QLabel("Radio traffic is public. Invitations, announcements, acknowledgements and retries may transmit over RF.")
        notice.setWordWrap(True); notice.setObjectName("muted"); box.addWidget(notice)
        self.error = QLabel(); self.error.setWordWrap(True); self.error.setStyleSheet("color:#fb7185"); self.error.hide(); box.addWidget(self.error)
        box.addStretch(1)
        buttons = QHBoxLayout(); buttons.addStretch()
        cancel = QPushButton("Cancel"); cancel.clicked.connect(self.reject); buttons.addWidget(cancel)
        self.create = QPushButton(); self.create.setObjectName("primaryButton"); self.create.clicked.connect(self._accept); buttons.addWidget(self.create)
        box.addLayout(buttons)
        self.mode.currentIndexChanged.connect(self._update)
        self.peer_input.textChanged.connect(self._update)
        self.peer_input.returnPressed.connect(self._accept)
        self._update()

    def _poker_variant_changed(self):
        if not self.poker_variant or not self.poker_hands:return
        quick=self.poker_hands.findData(1)
        self.poker_hands.model().item(quick).setEnabled(self.poker_variant.currentData()=="draw")
        if self.poker_hands.currentData()==1 and self.poker_variant.currentData()!="draw":
            self.poker_hands.setCurrentIndex(0)

    @property
    def options(self):
        if self.world_rules is not None:return {"rules":self.world_rules.currentData()}
        if self.poker_variant is None:return None
        return {"variant":self.poker_variant.currentData(),"hands":self.poker_hands.currentData()}

    def _update(self):
        hosted = self.mode.currentData() == "hosted"
        self.peer_label.setVisible(not hosted and self.settings.transport!="practice")
        self.peer_input.setVisible(not hosted and self.settings.transport!="practice")
        self.error.hide()
        if hosted:
            self.hint.setText("Announce this game to listening stations. You choose when to start and act as host.")
            self.create.setText("Announce open table")
        elif self.peer_input.text().strip():
            self.hint.setText("Send an invitation now. The match starts when the roster is full; larger tables can be started earlier.")
            self.create.setText("Create & invite")
        else:
            self.hint.setText("Create a saved lobby first. Invite other stations whenever you are ready.")
            self.create.setText("Create lobby")

    def _accept(self):
        hosted = self.mode.currentData() == "hosted"
        try:
            peer = station_name(self.peer_input.text()) if not hosted and self.peer_input.text().strip() else None
            if peer == self.settings.callsign:
                raise ValueError("Choose a different station — that is your callsign.")
        except ValueError as exc:
            self.error.setText(str(exc)); self.error.show(); return
        self.hosted, self.peer = hosted, peer
        self.accept()


class OnboardingDialog(QDialog):
    """Choose a play mode before asking for radio-specific settings."""
    def __init__(self, parent=None):
        super().__init__(parent)
        self.setWindowTitle("Welcome to Radio Arcade")
        self.setMinimumWidth(300); self.resize(450, 410)
        self.mode = None
        box = QVBoxLayout(self); box.setSpacing(12); box.setContentsMargins(20, 20, 20, 20)
        title = QLabel("Welcome to Radio Arcade"); title.setStyleSheet("font-size:22px;font-weight:800")
        title.setWordWrap(True); box.addWidget(title)
        intro = QLabel("Choose how you want to play. You can change this in Settings later.")
        intro.setWordWrap(True); box.addWidget(intro)
        for key, label, detail in (
            ("practice", "▶  Play against the computer", "Start immediately — no radio or callsign needed."),
            ("broadcast", "⌁  Connect my radio station", "Configure Data2G and play over the air."),
            ("observer", "◉  Watch games on the air", "Receive-only observer mode for a Data2G station."),
        ):
            button = QPushButton(label); button.setObjectName("onboarding-" + key)
            button.setMinimumHeight(44); button.clicked.connect(lambda _=False, mode=key: self.choose(mode))
            box.addWidget(button)
            hint = QLabel(detail); hint.setObjectName("muted"); hint.setWordWrap(True); box.addWidget(hint)
        box.addStretch(1)
        cancel = QPushButton("Cancel"); cancel.clicked.connect(self.reject); box.addWidget(cancel)
        self.setStyleSheet("""
            QDialog { background:#141424; color:#f5f7ff; }
            QLabel { color:#f5f7ff; }
            QLabel#muted { color:#a7a7bf; }
            QPushButton { background:#1d1d32; color:#f5f7ff; border:1px solid #554071;
                border-radius:8px; padding:8px; font-weight:600; }
            QPushButton#onboarding-practice { background:#00f5ff; color:#050509; }
            QPushButton:hover, QPushButton:focus { border:1px solid #00f5ff; }
        """)

    def choose(self, mode):
        self.mode = mode
        self.accept()


class ScorchedBattlefield(QWidget):
    shot_position = Signal(float, float)
    animation_finished = Signal()
    """Resolution-independent native rendering of the shared artillery state."""

    def __init__(self, view: dict, animate: bool = False, parent=None):
        super().__init__(parent)
        self.view = view
        self.preview: list[tuple[int, int]] = []
        self.aim_angle = 45
        self.aim_player = view.get("turn")
        assets = Path(__file__).with_name("web_assets")
        self.sprites = [QPixmap(str(assets / name)) for name in ("tank-teal.png", "tank-amber.png")]
        self.flight_progress = 1.0
        self._flight_started = 0.0
        self._flight_timer = QTimer(self)
        self._flight_timer.setInterval(16)
        self._flight_timer.timeout.connect(self._advance_flight)
        self.setMinimumSize(240, 165)
        self.setSizePolicy(QSizePolicy.Policy.Expanding, QSizePolicy.Policy.Expanding)
        self.setObjectName("scorchedBattlefield")
        if animate and len(view.get("trajectory", [])) > 1:
            self.flight_progress = 0.0
            self._flight_started = time.monotonic()
            self._flight_timer.start()

    def replay(self, view=None, started=None):
        if view is not None:
            self.view = view
        if len(self.view.get("trajectory", [])) < 2:
            return
        self.preview = []
        self._flight_started = time.monotonic() if started is None else started
        self.flight_progress = 0.0
        self._flight_timer.start()
        self._advance_flight()

    def _advance_flight(self):
        self.flight_progress = min(1.0, (time.monotonic() - self._flight_started) / 2.0)
        path = self.view.get("trajectory", [])
        if path:
            index = min(len(path) - 1, int(self.flight_progress * (len(path) - 1)))
            self.shot_position.emit(path[index][0], path[index][1])
        self.update()
        if self.flight_progress >= 1:
            if time.monotonic() - self._flight_started >= 4.4:
                self._flight_timer.stop()
                self.animation_finished.emit()

    def displayed_terrain(self):
        after = self.view["terrain"]
        if not self._flight_timer.isActive():
            return after
        before = self.view.get("previous_terrain", after)
        progress = max(0.0, min(1.0, (time.monotonic() - self._flight_started - 2.0) / .65))
        return [old + (new - old) * progress for old, new in zip(before, after)]

    def set_preview(self, path: list[tuple[int, int]], angle: int = 45, player: str | None = None):
        self.preview = path
        self.aim_angle = angle
        self.aim_player = player
        self.update()

    def paintEvent(self, _event):
        view = self.view
        painter = QPainter(self)
        painter.setRenderHint(QPainter.RenderHint.Antialiasing)
        painter.fillRect(self.rect(), QColor("#060b13"))
        margin = 12
        world_width, world_height = view["width"], view["sky_height"]
        scale = min((self.width() - 2 * margin) / world_width, (self.height() - 2 * margin) / world_height)
        ox = (self.width() - world_width * scale) / 2
        oy = (self.height() - world_height * scale) / 2
        painter.translate(ox, oy)
        painter.scale(scale, scale)
        sky = QLinearGradient(0, 0, 0, world_height)
        sky.setColorAt(0, QColor("#040810")); sky.setColorAt(0.4, QColor("#081425")); sky.setColorAt(0.75, QColor("#10243a")); sky.setColorAt(1, QColor("#183852"))
        painter.fillRect(0, 0, world_width, world_height, QBrush(sky))
        painter.setPen(Qt.PenStyle.NoPen)
        painter.setBrush(QColor(80, 130, 170, 30))
        distant = QPolygonF([QPointF(0, world_height)] +
                            [QPointF(x, world_height - 11 + ((x * 13 + 7) % 9) / 3) for x in range(world_width + 1)] +
                            [QPointF(world_width, world_height), QPointF(0, world_height)])
        painter.drawPolygon(distant)
        painter.setBrush(QColor(50, 90, 130, 42))
        mid = QPolygonF([QPointF(0, world_height)] +
                        [QPointF(x, world_height - 6 + ((x * 17 + 11) % 7) / 2.5) for x in range(world_width + 1)] +
                        [QPointF(world_width, world_height), QPointF(0, world_height)])
        painter.drawPolygon(mid)
        for i in range(46):
            star_color = QColor(167, 243, 208, 140) if i % 7 == 0 else QColor(254, 240, 138, 120) if i % 5 == 0 else QColor(217, 232, 251, 95)
            painter.setBrush(star_color)
            size = .045 if i % 5 else .08
            painter.drawEllipse(QPointF(((i * 187 + 43) % (world_width * 24)) / 24,
                                        ((i * 79 + 17) % (world_height * 12)) / 24), size, size)
        terrain = QPolygonF([QPointF(0, world_height)] +
                            [QPointF(x + .5, world_height - height) for x, height in enumerate(self.displayed_terrain())] +
                            [QPointF(world_width, world_height)])
        earth = QLinearGradient(0, world_height - 15, 0, world_height)
        earth.setColorAt(0, QColor("#1e3f34"))
        earth.setColorAt(0.5, QColor("#122620"))
        earth.setColorAt(1, QColor("#08120f"))
        painter.setBrush(QBrush(earth))
        painter.setPen(QPen(QColor("#00f5c4"), .14))
        painter.drawPolygon(terrain)
        def draw_path(points, color, dotted=False):
            if len(points) < 2:
                return
            path = QPainterPath(QPointF(points[0][0], world_height - points[0][1]))
            for x, y in points[1:]:
                path.lineTo(x, world_height - y)
            if dotted:
                glow_pen = QPen(QColor(0, 245, 196, 45), .24)
                painter.setPen(glow_pen); painter.setBrush(Qt.BrushStyle.NoBrush); painter.drawPath(path)
                pen = QPen(QColor("#00f5c4"), .10)
                pen.setStyle(Qt.PenStyle.DashLine)
            else:
                glow_pen = QPen(QColor(255, 180, 80, 60), .26)
                painter.setPen(glow_pen); painter.setBrush(Qt.BrushStyle.NoBrush); painter.drawPath(path)
                pen = QPen(QColor(color), .13)
            painter.setPen(pen); painter.setBrush(Qt.BrushStyle.NoBrush); painter.drawPath(path)
        trajectory = view.get("trajectory", [])
        if self.flight_progress < 1 and trajectory:
            position = self.flight_progress * (len(trajectory) - 1)
            index = min(len(trajectory) - 2, int(position))
            fraction = position - index
            start = trajectory[index]; end = trajectory[index + 1]
            location = (start[0] + (end[0] - start[0]) * fraction,
                        start[1] + (end[1] - start[1]) * fraction)
            draw_path(trajectory[:index + 1] + [location], "#ffb84d")
            halo = QRadialGradient(QPointF(location[0], world_height - location[1]), .55)
            halo.setColorAt(0, QColor(255, 255, 220, 240))
            halo.setColorAt(0.4, QColor(255, 170, 50, 180))
            halo.setColorAt(1, QColor(255, 60, 20, 0))
            painter.setPen(Qt.PenStyle.NoPen); painter.setBrush(QBrush(halo))
            painter.drawEllipse(QPointF(location[0], world_height - location[1]), .55, .55)
        draw_path([(x / 1000, y / 1000) for x, y in self.preview], "#00f5c4", True)
        impact = view.get("impact")
        if impact and impact["kind"] != "edge" and self.flight_progress >= 1:
            cx, cy = impact["x"], world_height - impact["y"]
            radius = view["weapons"][impact["weapon"]]["radius"]
            age = max(0.0, time.monotonic() - self._flight_started - 2.0)
            flashing = self._flight_timer.isActive()
            if flashing:
                fade = max(0.0, 1.0 - age / 2.4)
                spread = min(1.0, age / .35)
                painter.setPen(QPen(QColor(255, 215, 155, int(200 * fade)), .15))
                painter.setBrush(Qt.BrushStyle.NoBrush)
                painter.drawEllipse(QPointF(cx, cy), radius * (1 + age * 2), radius * (.6 + age))
                for i in range(10):
                    dx = ((i * 17) % 13 - 6) * .2
                    smoke = QColor(65, 61, 58, int(125 * fade))
                    painter.setPen(Qt.PenStyle.NoPen); painter.setBrush(smoke)
                    painter.drawEllipse(QPointF(cx + dx * (1 + age), cy - age * (1.5 + i % 3)),
                                        radius * (.2 + age * .3), radius * (.3 + age * .4))
                if age < 1.2:
                    size = radius * (.4 + spread * 1.4) * (1 - age / 1.8)
                    glow = QRadialGradient(QPointF(cx, cy), max(.1, size))
                    glow.setColorAt(0, QColor(255, 255, 220, int(255 * fade)))
                    glow.setColorAt(.25, QColor(255, 220, 80, int(255 * fade)))
                    glow.setColorAt(.65, QColor(255, 85, 20, int(220 * fade)))
                    glow.setColorAt(1, QColor(170, 30, 10, 0))
                    painter.setBrush(QBrush(glow)); painter.drawEllipse(QPointF(cx, cy), size, size)
                for i in range(38):
                    direction = i * 6.283185307 / 38
                    speed = 2 + (i * 7 % 13) * .4
                    dx, dy = cos(direction) * speed * age, -abs(sin(direction)) * speed * age + age * age * 2
                    painter.setBrush(QColor(255, 175, 70, int(255 * fade)) if i % 3 else QColor(105, 76, 48, int(255 * fade)))
                    painter.drawEllipse(QPointF(cx + dx, cy + dy), .09 + i % 3 * .035, .09 + i % 3 * .035)
            else:
                painter.setPen(QPen(QColor(80, 52, 37, 160), .16))
                painter.setBrush(Qt.BrushStyle.NoBrush)
                scar = QPainterPath()
                connected = False
                for column, (before, after) in enumerate(zip(view.get("previous_terrain", view["terrain"]), view["terrain"])):
                    if before > after:
                        point = QPointF(column + .5, world_height - after)
                        if connected: scar.lineTo(point)
                        else: scar.moveTo(point)
                        connected = True
                    else:
                        connected = False
                painter.drawPath(scar)
        for index, tank in enumerate(view["tanks"]):
            x, y = tank["x"], world_height - tank["world_y"]
            y -= self.displayed_terrain()[tank["x"]] - view["terrain"][tank["x"]]
            if self._flight_timer.isActive() and self.flight_progress < .18 and tank["player"] == view.get("last_actor"):
                x += (-.14 if index == 0 else .14) * sin(self.flight_progress / .18 * 3.14159)
            if self._flight_timer.isActive() and self.flight_progress >= 1 and view.get("last_damage", [0, 0])[index]:
                x += .12 * sin(time.monotonic() * 45)
            if tank["shielded"]:
                painter.setPen(QPen(QColor("#00f5c4"), .14))
                shield_glow = QRadialGradient(QPointF(x, y), 1.2)
                shield_glow.setColorAt(0, QColor(0, 245, 196, 15))
                shield_glow.setColorAt(0.7, QColor(0, 245, 196, 50))
                shield_glow.setColorAt(1, QColor(0, 245, 196, 0))
                painter.setBrush(QBrush(shield_glow))
                painter.drawEllipse(QPointF(x, y), 1.2, .95)
            painter.setPen(QPen(QColor("#142333"), .11))
            painter.setBrush(QColor("#00f5c4" if index == 0 else "#fbbf24"))
            if not self.sprites[index].isNull():
                painter.drawPixmap(QRectF(x - 1.05, y - .96, 2.1, 1.45), self.sprites[index],
                                   QRectF(self.sprites[index].rect()))
            else:
                painter.drawRoundedRect(QRectF(x - .65, y - .25, 1.3, .55), .15, .15)
            painter.setPen(QPen(QColor("#e7edf4"), .15, Qt.PenStyle.SolidLine, Qt.PenCapStyle.RoundCap))
            angle = (self.aim_angle if tank["player"] == self.aim_player else
                     view["last_action_parameter"] if tank["player"] == view.get("last_actor") and
                     view.get("impact") else 45)
            direction = 1 if index == 0 else -1
            barrel_x, barrel_y = x + direction * .15, y - .48
            theta = angle * 3.1415926535 / 180
            painter.drawLine(QPointF(barrel_x, barrel_y),
                             QPointF(barrel_x + direction * 1.0 * cos(theta), barrel_y - 1.0 * sin(theta)))
            hp = tank["hp"]
            hp_ratio = max(0.0, min(1.0, hp / 100.0))
            bar_w = 2.4; bar_h = .28; bar_x = x - bar_w / 2; bar_y = y - 1.6
            painter.setPen(QPen(QColor(15, 23, 42, 200), .06))
            painter.setBrush(QColor(10, 15, 25, 220))
            painter.drawRoundedRect(QRectF(bar_x, bar_y, bar_w, bar_h), .06, .06)
            fill_color = QColor("#00f5c4") if hp > 45 else QColor("#fbbf24") if hp > 20 else QColor("#f43f5e")
            painter.setPen(Qt.PenStyle.NoPen); painter.setBrush(fill_color)
            painter.drawRoundedRect(QRectF(bar_x + .03, bar_y + .03, max(.1, (bar_w - .06) * hp_ratio), bar_h - .06), .04, .04)
            painter.setPen(QColor("#ffffff"))
            painter.setFont(QFont("Sans Serif", 7))
            painter.save(); painter.scale(1 / scale, 1 / scale)
            painter.drawText(QPointF(x * scale - 22, (y - .7) * scale), f"{tank['hp']} HP")
            painter.restore()
        painter.end()


class SettingsDialog(QDialog):
    def __init__(self, settings: Settings, parent=None):
        super().__init__(parent)
        self.setObjectName("settingsDialog")
        self.setWindowTitle("Station settings · Radio Arcade")
        self.setMinimumSize(300, 300)
        self.settings = settings
        outer = QVBoxLayout(self)
        title = QLabel("Connect your station")
        title.setObjectName("dialogTitle")
        outer.addWidget(title)
        subtitle = QLabel("Choose a play mode. Radio settings appear only when needed.")
        subtitle.setObjectName("muted")
        subtitle.setWordWrap(True)
        outer.addWidget(subtitle)
        form_host = QWidget(); form_host.setObjectName("settingsFormHost")
        form = QFormLayout(form_host)
        if parent and parent.width() < 500:
            form.setRowWrapPolicy(QFormLayout.RowWrapPolicy.WrapAllRows)
        self.callsign = QLineEdit(settings.callsign)
        self.callsign.setPlaceholderText("N0CALL")
        self.locator = QLineEdit(settings.locator)
        self.locator.setPlaceholderText("CN85 or CN85pm (optional)")
        self.locator.setMaxLength(8)
        self.locator.setToolTip("Arcade Live submissions use only the configured four-character square when supported by the host.")
        self.host = QLineEdit(settings.host)
        self.transport = QComboBox()
        self.transport.addItem("Broadcast · KISS", "broadcast")
        self.transport.addItem("Connected · VARA-like", "connected")
        self.transport.addItem("Local practice · vs computer", "practice")
        self.transport.setCurrentIndex(max(0, self.transport.findData(settings.transport)))
        self.group = QLineEdit(settings.group)
        self.broadcast_framing = QComboBox()
        self.broadcast_framing.addItem("Ragtime compatible (D2G) · recommended", "ragtime")
        self.broadcast_framing.addItem("Native / legacy (RAGAMES)", "native")
        self.broadcast_framing.setCurrentIndex(max(
            0, self.broadcast_framing.findData(settings.broadcast_framing)))
        self.broadcast_mode = QLineEdit(settings.broadcast_mode)
        self.broadcast_mode.setPlaceholderText("Blank = Data2G default · e.g. n10-qpsk-r1/5")
        self.station_id_mode = QComboBox()
        self.station_id_mode.addItem("Data2G CWID · fallback to data ID", "auto")
        self.station_id_mode.addItem("Radio Arcade data ID", "application")
        self.station_id_mode.setCurrentIndex(max(0, self.station_id_mode.findData(settings.station_id_mode)))
        self.cw_wpm = QSpinBox(); self.cw_wpm.setRange(15, 40); self.cw_wpm.setValue(settings.cw_wpm)
        self.command_port = QSpinBox(); self.command_port.setRange(1, 65535); self.command_port.setValue(settings.command_port)
        self.kiss_port = QSpinBox(); self.kiss_port.setRange(1, 65535); self.kiss_port.setValue(settings.kiss_port)
        self.scheme = QComboBox(); self.scheme.addItem("Midnight", "midnight"); self.scheme.addItem("Daylight", "daylight")
        self.scheme.addItem("Monochrome", "monochrome")
        self.scheme.setCurrentIndex(max(0, self.scheme.findData(settings.color_scheme)))
        self.sound = QCheckBox("Play sounds"); self.sound.setChecked(settings.sound_enabled)
        self.ai_difficulty = QComboBox()
        for label,value in (("Casual · relaxed moves","casual"),
                            ("Standard · tactical play","standard"),
                            ("Challenging · deeper search","challenging")):
            self.ai_difficulty.addItem(label,value)
        self.ai_difficulty.setObjectName("aiDifficulty")
        self.ai_difficulty.setCurrentIndex(max(0,self.ai_difficulty.findData(settings.ai_difficulty)))
        self.experimental_games = QCheckBox("Developer prototype access")
        self.experimental_games.setToolTip(
            "Allow direct API tests of shelved games. Signal Siege remains hidden from normal game and CQ choices.")
        self.experimental_games.setChecked(settings.experimental_games)
        self.observer = QCheckBox("Receive-only observer")
        self.observer.setToolTip("Manual snapshot requests still transmit")
        self.observer.setChecked(settings.observer_mode)
        self.dx_cluster_url = QLineEdit(settings.dx_cluster_url)
        self.dx_cluster_url.setPlaceholderText("https://cluster.example.org")
        form.addRow("Play mode", self.transport)
        form.addRow("Callsign / local name", self.callsign)
        form.addRow("Station locator", self.locator)
        form.addRow("Data2G host", self.host)
        self.advanced = QPushButton("Advanced radio settings ▸"); self.advanced.setCheckable(True)
        form.addRow(self.advanced)
        form.addRow("Broadcast framing", self.broadcast_framing)
        form.addRow("Legacy broadcast group", self.group)
        form.addRow("Broadcast modem mode", self.broadcast_mode)
        form.addRow("Station identification", self.station_id_mode)
        form.addRow("CW ID speed (WPM)", self.cw_wpm)
        form.addRow("Command port", self.command_port)
        form.addRow("KISS port", self.kiss_port)
        form.addRow("Color scheme", self.scheme)
        form.addRow("Sound", self.sound)
        form.addRow("Practice AI", self.ai_difficulty)
        form.addRow("Games", self.experimental_games)
        form.addRow("Observer", self.observer)
        form.addRow("DX Cluster URL", self.dx_cluster_url)
        def update_mode():
            mode = self.transport.currentData()
            radio = mode != "practice"
            broadcast = mode == "broadcast"
            form.setRowVisible(self.ai_difficulty, not radio)
            form.setRowVisible(self.host, radio)
            form.setRowVisible(self.advanced, radio)
            form.setRowVisible(self.observer, broadcast)
            show_advanced = radio and self.advanced.isChecked()
            self.advanced.setText("Advanced radio settings ▾" if show_advanced else "Advanced radio settings ▸")
            for field in (self.command_port, self.station_id_mode, self.cw_wpm, self.dx_cluster_url):
                form.setRowVisible(field, show_advanced)
            for field in (self.group, self.broadcast_framing, self.broadcast_mode, self.kiss_port):
                form.setRowVisible(field, show_advanced and broadcast)
            if not broadcast:
                self.observer.setChecked(False)
            self.callsign.setPlaceholderText("PLAYER (optional)" if not radio else "N0CALL")
        self.transport.currentIndexChanged.connect(update_mode)
        self.advanced.toggled.connect(update_mode)
        update_mode()
        form_scroll = QScrollArea(); form_scroll.setObjectName("settingsFormScroll")
        form_scroll.setFrameShape(QFrame.Shape.NoFrame)
        form_scroll.setWidgetResizable(True)
        form_scroll.setWidget(form_host)
        outer.addWidget(form_scroll, 1)
        buttons = QHBoxLayout(); buttons.addStretch(1)
        cancel = QPushButton("Cancel"); cancel.clicked.connect(self.reject)
        save = QPushButton("Save settings" if settings.transport == "practice" else "Save and connect"); save.setObjectName("primaryButton"); save.clicked.connect(self._save)
        self.transport.currentIndexChanged.connect(lambda: save.setText("Save settings" if self.transport.currentData() == "practice" else "Save and connect"))
        buttons.addWidget(cancel); buttons.addWidget(save); outer.addLayout(buttons)
        if parent:
            self.resize(max(300, min(520, parent.width() - 16)),
                        max(300, min(640, parent.height() - 16)))

    def _save(self):
        try:
            call = station_name(self.callsign.text() or ("PLAYER" if self.transport.currentData() == "practice" else ""))
            if self.transport.currentData() != "practice" and call == "PLAYER":
                raise ValueError("Replace the local PLAYER name with your station callsign for radio play.")
            from .live_dx_profile import station_grid
            locator=self.locator.text().strip().upper()
            if locator and not station_grid(locator):raise ValueError("Enter a valid 4, 6 or 8-character Maidenhead locator.")
            group = group_name(self.group.text()) if self.transport.currentData() == "broadcast" else self.settings.group
        except ValueError as exc:
            QMessageBox.warning(self, "Check settings", str(exc))
            return
        self.settings.callsign = call
        self.settings.locator = locator
        self.settings.host = self.host.text().strip() or "127.0.0.1"
        self.settings.transport = self.transport.currentData()
        if self.observer.isChecked() and self.settings.transport != "broadcast":
            QMessageBox.warning(self, "Observer mode", "Select Broadcast · KISS for observer mode.")
            return
        self.settings.observer_mode = self.observer.isChecked()
        self.settings.group = group
        self.settings.broadcast_mode = self.broadcast_mode.text().strip().lower()
        self.settings.broadcast_framing = self.broadcast_framing.currentData()
        self.settings.station_id_mode = self.station_id_mode.currentData()
        self.settings.cw_wpm = self.cw_wpm.value()
        self.settings.command_port = self.command_port.value()
        self.settings.kiss_port = self.kiss_port.value()
        self.settings.color_scheme = self.scheme.currentData()
        self.settings.sound_enabled = self.sound.isChecked()
        self.settings.ai_difficulty = self.ai_difficulty.currentData()
        self.settings.experimental_games = self.experimental_games.isChecked()
        self.settings.dx_cluster_url = self.dx_cluster_url.text().strip()
        self.settings.save()
        self.accept()


class ServiceWorker(QThread):
    ready = Signal(object)
    failed = Signal(str)
    def __init__(self, settings: Settings, parent=None):
        super().__init__(parent); self.settings = settings
    def run(self):
        try: self.ready.emit(create_service(self.settings))
        except Exception as exc: self.failed.emit(str(exc))


class TaskSignals(QObject):
    done = Signal(object)
    failed = Signal(str)


class Task(QRunnable):
    def __init__(self, fn: Callable):
        super().__init__(); self.fn = fn; self.signals = TaskSignals()
    @Slot()
    def run(self):
        try: self.signals.done.emit(self.fn())
        except Exception as exc: self.signals.failed.emit(str(exc))


class EventBridge(QObject):
    received = Signal(object)


class ArcadeWindow(QMainWindow):
    def __init__(self, settings: Settings, embedded_engine: ArcadeService | None = None):
        super().__init__()
        from PySide6.QtGui import QIcon
        self.setWindowIcon(QIcon(str(Path(__file__).with_name("web_assets") / "arcade-brand-icon.png")))
        self._embedded_engine = embedded_engine
        self.settings = settings
        self.engine: ArcadeService | None = None
        self.unsubscribe = None
        self._ui_settings = QSettings("Radio Arcade", "Radio Arcade")
        # Independent of window-size breakpoints: the operator can force the
        # short Active Table header even on a large display. Stored locally.
        self._table_info_compact = self._ui_settings.value(
            f"compactTableInfo/{settings.callsign}", False, type=bool)
        self.selected_id: str | None = self._ui_settings.value(f"selectedTable/{settings.callsign}") or None
        self._table_list_initialized = False
        self._chat_visible = settings.transport != "practice"
        self._focus_mode = False
        self._connecting = False
        self._move_jobs = set()
        self._creating_table = False
        self._delivery_status = {}
        self._action_errors = {}
        saved_unread = self._ui_settings.value(f"unreadTables/{settings.callsign}", {})
        self._unread_by_session: dict[str, int] = {
            str(key): int(value) for key, value in (saved_unread.items() if isinstance(saved_unread, dict) else [])
            if str(value).isdigit() and int(value) > 0
        }
        self._preserve_empty_selection = False
        self._completion_tracker = CompletionTracker()
        self._result_dialog = None
        self._pending_result_id = None
        self._completion_timer = QTimer(self); self._completion_timer.setSingleShot(True)
        self._completion_timer.timeout.connect(self._finish_scorched_result)
        self._sync_retry_timer = QTimer(self); self._sync_retry_timer.setInterval(1000)
        self._sync_retry_timer.timeout.connect(self._refresh_sync_retry)
        self._sync_retry_timer.start()
        self._board_signature = None
        self._last_scorched_animation_key = None
        self._scorched_weapons = {}
        self._scorched_aim = {}
        self._scorched_camera = {}
        self._move_cue_seen = {}
        self._last_move_ripple = None
        self._word_drafts = {}
        self._poker_discards = {}
        self._battleship_drafts = {}
        self._fleet_deployments = set()
        self._event_bridge = EventBridge(self)
        self._event_bridge.received.connect(self._on_event, Qt.ConnectionType.QueuedConnection)
        self._pool = QThreadPool.globalInstance()
        self._tasks: set[Task] = set()
        self.setWindowTitle("Radio Arcade")
        self.resize(1320, 820)
        self.setMinimumSize(360, 400)
        self._build_ui()
        # Keep game and CQ choices usable while the radio service is offline.
        # The controls used to retain only their two starter placeholders until
        # a connection succeeded, making the experimental setting appear inert.
        self._populate_games()
        self._apply_style()
        self._update_status("Starting up", False)
        self._show_session(None)
        self._update_compact_layout()

    def _build_ui(self):
        root = QWidget(); root.setObjectName("root")
        self.setCentralWidget(root)
        layout = QVBoxLayout(root); layout.setContentsMargins(18, 16, 18, 14); layout.setSpacing(14)
        self.root_layout = layout
        top_frame = QFrame(); top_frame.setObjectName("topbarFrame")
        self.top_frame = top_frame
        top_layout = QHBoxLayout(top_frame); top_layout.setContentsMargins(16, 8, 16, 8); top_layout.setSpacing(12)
        self.brand = QLabel("◈  RADIO ARCADE"); self.brand.setObjectName("brand")
        assets = Path(__file__).with_name("web_assets")
        self._brand_logo = QPixmap(str(assets / "arcade-brand-logo.png"))
        self._brand_icon = QPixmap(str(assets / "arcade-brand-icon.png"))
        self.brand.setAccessibleName("Radio Arcade")
        self._set_header_brand(compact=False)
        top_layout.addWidget(self.brand)
        self.transport_label = QLabel("DATA2G · RADIO GAMES"); self.transport_label.setObjectName("eyebrow")
        top_layout.addWidget(self.transport_label); top_layout.addStretch(1)
        status_pill = QFrame(); status_pill.setObjectName("statusPill")
        self.status_pill = status_pill
        pill_layout = QHBoxLayout(status_pill); pill_layout.setContentsMargins(10, 4, 12, 4); pill_layout.setSpacing(8)
        self.link_dot = QLabel("●"); self.link_dot.setObjectName("statusDot")
        self.status_label = QLabel("Starting up"); self.status_label.setObjectName("statusText")
        pill_layout.addWidget(self.link_dot); pill_layout.addWidget(self.status_label)
        self.reconnect_button = QPushButton("Reconnect")
        self.reconnect_button.setToolTip("Reconnect to Data2G")
        self.reconnect_button.setVisible(False)
        self.reconnect_button.clicked.connect(lambda: self.connect_service(manual=True))
        pill_layout.addWidget(self.reconnect_button)
        top_layout.addWidget(status_pill)
        self._auto_reconnect_attempts = 0
        self._reconnect_timer = QTimer(self)
        self._reconnect_timer.setSingleShot(True)
        self._reconnect_timer.timeout.connect(self._retry_data2g_connect)
        self.tx_activity = QLabel(""); self.tx_activity.setObjectName("muted")
        top_layout.addWidget(self.tx_activity)
        self.tx_toggle = QPushButton("TX ENABLED" if self.settings.tx_enabled else "TX DISABLED")
        self.tx_toggle.setObjectName("txToggle")
        self.tx_toggle.setCheckable(True); self.tx_toggle.setChecked(self.settings.tx_enabled)
        self.tx_toggle.setToolTip("Allow or block outgoing Data2G traffic")
        self.tx_toggle.toggled.connect(self._set_tx_enabled)
        self.tx_toggle.setEnabled(self.settings.transport != "practice")
        top_layout.addWidget(self.tx_toggle)
        self.chat_toggle = QPushButton("Chat"); self.chat_toggle.setCheckable(True)
        self.chat_toggle.setChecked(self._chat_visible); self.chat_toggle.toggled.connect(self._toggle_chat)
        self.chat_toggle.setToolTip("Show or hide the players and chat panel")
        self.focus_toggle = QPushButton("Focus"); self.focus_toggle.setCheckable(True)
        self.focus_toggle.setToolTip("Hide sidebars and focus on the game")
        self.focus_toggle.toggled.connect(self._toggle_focus)
        top_layout.addWidget(self.chat_toggle); top_layout.addWidget(self.focus_toggle)
        # The web header has a Scores shortcut. Give the native UI equivalent
        # one-click access even in Focus mode and on compact Table/Chat tabs.
        self.global_scores_button = QPushButton("🏆 Scores")
        self.global_scores_button.setObjectName("globalScoresButton")
        self.global_scores_button.setToolTip("Heard-on-air Arcade Points leaderboard")
        self.global_scores_button.clicked.connect(self._show_arcade_scores)
        top_layout.addWidget(self.global_scores_button)
        # Standalone owns its own Qt shifter. The native Ragtime plugin
        # intentionally continues using Ragtime's original Gear button.
        self.gearshift_button=QPushButton('⚙ Gear')
        self.gearshift_button.setObjectName('gearshiftButton')
        self.gearshift_button.setToolTip('Data2G gear selection · Ragtime-style mode ladder')
        self.gearshift_button.setEnabled(self._embedded_engine is None and
                                        self.settings.transport=='broadcast')
        self.gearshift_button.clicked.connect(self._show_gearshift)
        top_layout.addWidget(self.gearshift_button)
        self.live_games_button = QPushButton("Live Games")
        from .live_desktop import show_live_games
        self.live_games_button.clicked.connect(lambda:show_live_games(self))
        top_layout.addWidget(self.live_games_button)

        self.settings_button = QPushButton("⚙  Settings"); self.settings_button.setObjectName("settingsButton")
        self.settings_button.clicked.connect(self._edit_settings)
        top_layout.addWidget(self.settings_button)
        layout.addWidget(top_frame)
        # Always visible across lobby/game/focus views. Never show a fictional
        # RF percentage: Data2G may queue the handed-off packet for later TX.
        self.tx_phase_label = QLabel("RF idle")
        self.tx_phase_label.setMinimumWidth(145)
        self.tx_phase_label.setObjectName("txPhaseLabel")
        self.tx_phase_label.setToolTip("Radio transmission state; this is not a measured on-air percentage")
        self.tx_phase_progress = QProgressBar()
        self.tx_phase_progress.setObjectName("txPhaseProgress")
        self.tx_phase_progress.setTextVisible(False)
        self.tx_phase_progress.setRange(0,100)
        self.tx_phase_progress.setValue(0)
        self.tx_phase_progress.setAccessibleName("Radio transmit and confirmation state")
        # The former 7px unstyled bar disappeared against the dark background
        # at its zero (idle) value. Always draw a visible track, not just the
        # moving/finished chunk. Unknown RF duration stays indeterminate.
        self.tx_phase_progress.setFixedHeight(13)
        self.tx_phase_progress.setMinimumWidth(80)
        self.tx_phase_progress.setStyleSheet("""
            QProgressBar#txPhaseProgress {
                border: 1px solid #486b83; border-radius: 6px;
                background: #183043;
            }
            QProgressBar#txPhaseProgress::chunk {
                background: #21cba6; border-radius: 5px;
            }
        """)
        tx_strip = QHBoxLayout()
        tx_strip.setContentsMargins(4,0,4,0)
        tx_strip.addWidget(self.tx_phase_label)
        tx_strip.addWidget(self.tx_phase_progress,1)
        self.gossip_countdown_label=QLabel("")
        self.gossip_countdown_label.setObjectName("muted")
        self.gossip_countdown_label.hide()
        tx_strip.addWidget(self.gossip_countdown_label)
        self.gossip_cancel_button=QPushButton("Cancel gossip")
        self.gossip_cancel_button.setToolTip("Cancel the planned score postcard for this turn; sends no radio data")
        self.gossip_cancel_button.clicked.connect(self._cancel_score_gossip)
        self.gossip_cancel_button.hide()
        tx_strip.addWidget(self.gossip_cancel_button)
        self._gossip_ui_timer=QTimer(self)
        self._gossip_ui_timer.timeout.connect(self._refresh_tx_phase)
        layout.addLayout(tx_strip)

        splitter = QSplitter(Qt.Orientation.Horizontal); splitter.setChildrenCollapsible(False)
        self.desktop_splitter = splitter
        left = self._card("GAMES", "Your tables")
        left.setMinimumWidth(245)
        left_layout = left.layout()
        left_layout.setContentsMargins(14, 14, 14, 14)
        left_layout.setSpacing(8)
        self.library_button = QPushButton("＋  New game")
        self.library_button.setObjectName("primaryButton")
        self.library_button.setMinimumHeight(38)
        self.library_button.clicked.connect(self._browse_games)
        left_layout.addWidget(self.library_button)
        self.history_button=QPushButton("Match history");self.history_button.setObjectName("historyButton")
        self.history_button.clicked.connect(self._show_history);left_layout.addWidget(self.history_button)
        self.high_scores_button=QPushButton("🏆 Heard high scores")
        self.high_scores_button.clicked.connect(self._show_arcade_scores)
        left_layout.addWidget(self.high_scores_button)
        self.session_list = QListWidget(); self.session_list.setObjectName("sessionList")
        self.session_list.currentItemChanged.connect(self._select_item)
        self.session_list.setMinimumHeight(70)
        self.session_list.setHorizontalScrollBarPolicy(Qt.ScrollBarPolicy.ScrollBarAlwaysOff)
        self.session_list.setTextElideMode(Qt.TextElideMode.ElideRight)
        self.session_search = QLineEdit(); self.session_search.setPlaceholderText("Find game or station…")
        self.session_search.setClearButtonEnabled(True)
        self.session_filter = QComboBox(); self.session_filter.addItem("All tables", "all")
        self.session_filter.addItem("Your move", "your-turn")
        self.session_filter.addItem("Waiting", "waiting")
        self.session_filter.addItem("Needs resync", "resync")
        self.session_filter.addItem("Unread chat", "unread")
        self.session_filter.addItem("Completed", "finished")
        self.session_filter.addItem("Invitations", "invited")
        self.session_search.setMinimumWidth(0)
        self.session_search.setSizePolicy(QSizePolicy.Policy.Ignored, QSizePolicy.Policy.Fixed)
        self.session_filter.setMinimumWidth(92)
        self.session_search.textChanged.connect(self._refresh_sessions)
        self.session_filter.currentIndexChanged.connect(self._refresh_sessions)
        table_filter_row = QHBoxLayout(); table_filter_row.setSpacing(6)
        table_filter_row.addWidget(self.session_search, 1); table_filter_row.addWidget(self.session_filter)
        left_layout.addLayout(table_filter_row)
        left_layout.addWidget(self.session_list, 2)
        self.cq_toggle = QPushButton("⌁  Find players")
        self.cq_toggle.clicked.connect(self._open_matching)
        left_layout.insertWidget(1, self.cq_toggle)
        self.cq_dialog = QDialog(self)
        self.cq_dialog.setWindowTitle("Find players · Radio Arcade")
        self.cq_dialog.resize(570, 450)
        cq_layout = QVBoxLayout(self.cq_dialog)
        cq_layout.setContentsMargins(20, 20, 20, 20)
        cq_layout.setSpacing(10)
        title = QLabel("FIND PLAYERS"); title.setObjectName("dialogTitle")
        cq_layout.addWidget(title)
        intro = QLabel("Call CQ to find an opponent, or make yourself available for matching calls.")
        intro.setWordWrap(True); intro.setObjectName("muted")
        cq_layout.addWidget(intro)
        self.new_game_toggle = QPushButton("Game setup ▸")
        self.new_game_toggle.setCheckable(True)
        self.new_game_toggle.toggled.connect(self._toggle_new_game_setup)
        left_layout.addWidget(self.new_game_toggle)
        tools_scroll = QScrollArea(); tools_scroll.setWidgetResizable(True)
        self.tools_scroll = tools_scroll
        tools_scroll.setMinimumHeight(90)
        self.new_game_toggle.setChecked(True)
        tools_scroll.setObjectName("toolsScroll"); tools_scroll.setFrameShape(QFrame.Shape.NoFrame)
        tools_scroll.setHorizontalScrollBarPolicy(Qt.ScrollBarPolicy.ScrollBarAlwaysOff)
        tools_scroll.viewport().setObjectName("toolsViewport")
        tools_widget = QWidget(); tools_widget.setObjectName("toolsContent"); tools_layout = QVBoxLayout(tools_widget)
        tools_layout.setContentsMargins(0, 10, 2, 4); tools_layout.setSpacing(10)
        tools_scroll.setWidget(tools_widget)
        left_layout.addWidget(tools_scroll, 2)
        tools_layout.addWidget(QLabel("START A GAME"), 0)
        self.game_choice = QComboBox(); self.game_choice.setObjectName("field")
        self.game_choice.addItem("Tic-tac-toe", "tic-tac-toe")
        self.game_choice.addItem("Nim · 2–4 players", "nim")
        tools_layout.addWidget(self.game_choice)
        self.hosted_checkbox = QCheckBox("Host / dealer · public broadcast table")
        self.hosted_checkbox.setEnabled(self.settings.transport == "broadcast" and not self.settings.observer_mode)
        self.hosted_checkbox.toggled.connect(self._update_new_game_mode)
        tools_layout.addWidget(self.hosted_checkbox)
        self.peer_input = QLineEdit(); self.peer_input.setPlaceholderText("Opponent callsign")
        tools_layout.addWidget(self.peer_input)
        self.create_hint = QLabel(); self.create_hint.setObjectName("muted")
        self.create_hint.setWordWrap(True); tools_layout.addWidget(self.create_hint)
        self._update_new_game_mode()
        self.connect_button = QPushButton("Connect / resume peer"); self.connect_button.clicked.connect(self._connect_peer)
        self.disconnect_button = QPushButton("Disconnect radio link"); self.disconnect_button.clicked.connect(self._disconnect_peer)
        self.connect_button.setVisible(self.settings.transport == "connected")
        self.disconnect_button.setVisible(self.settings.transport == "connected")
        tools_layout.addWidget(self.connect_button); tools_layout.addWidget(self.disconnect_button)
        self.new_button = QPushButton("＋  New game"); self.new_button.setObjectName("primaryButton")
        self.new_button.clicked.connect(self._new_game)
        self.new_button.setMinimumHeight(42)
        tools_layout.addWidget(self.new_button)
        self.cq_choice = QComboBox(); self.cq_choice.setObjectName("field")
        self.cq_choice.addItem("Any game", None)
        self.cq_choice.currentIndexChanged.connect(self._matching_scope_changed)
        self.cq_send = QPushButton("Call CQ"); self.cq_send.setObjectName("primaryButton")
        self.cq_send.clicked.connect(self._call_cq)
        self.cq_legacy = QPushButton("Legacy")
        self.cq_legacy.setToolTip("26-byte CQ for older Radio Arcade plugins; slower on narrow FSK.")
        self.cq_legacy.clicked.connect(lambda: self._call_cq(legacy=True))
        search_row = QHBoxLayout()
        search_row.addWidget(self.cq_choice, 1)
        search_row.addWidget(self.cq_send)
        search_row.addWidget(self.cq_legacy)
        cq_layout.addLayout(search_row)
        self.cq_available = QCheckBox("Available to play · answer matching CQs")
        self.cq_available.clicked.connect(self._set_matching_availability)
        availability_row = QHBoxLayout()
        availability_row.addWidget(self.cq_available, 1)
        self.cq_reply_games = QPushButton("Answer CQs for…")
        self.cq_reply_games.clicked.connect(self._edit_reply_games)
        availability_row.addWidget(self.cq_reply_games)
        cq_layout.addLayout(availability_row)
        self.cq_status = QLabel("No players heard yet."); self.cq_status.setWordWrap(True)
        self.cq_status.setObjectName("muted"); cq_layout.addWidget(self.cq_status)
        self.cq_list = QListWidget(); self.cq_list.setMinimumHeight(100)
        self.cq_list.setObjectName("discoveryStations")
        self.cq_list.currentItemChanged.connect(self._matching_selection_changed)
        self.cq_list.itemDoubleClicked.connect(lambda _: self._answer_cq())
        cq_layout.addWidget(self.cq_list, 1)
        buttons = QHBoxLayout()
        self.cq_answer = QPushButton("Transmit invitation"); self.cq_answer.setObjectName("primaryButton")
        self.cq_answer.clicked.connect(self._answer_cq); self.cq_answer.setEnabled(False)
        close = QPushButton("Close"); close.clicked.connect(self.cq_dialog.close)
        buttons.addWidget(close); buttons.addStretch(); buttons.addWidget(self.cq_answer)
        cq_layout.addLayout(buttons)
        self._match_feedback = ""
        self._update_cq_visibility()
        self.cq_timer = QTimer(self)
        self.cq_timer.setInterval(60_000)
        self.cq_timer.timeout.connect(self._refresh_cq)
        self.cq_timer.start()
        self.invite_button = QPushButton("Invite to selected lobby"); self.invite_button.clicked.connect(self._invite_player)
        tools_layout.addWidget(self.invite_button)
        self.join_button = QPushButton("Join broadcast table"); self.join_button.clicked.connect(self._join_game)

        self.announce_button = QPushButton("Re-announce lobby"); self.announce_button.clicked.connect(self._announce_game)
        tools_layout.addWidget(self.announce_button)
        self.spot_button = QPushButton("✦  Spot my game · DX Cluster"); self.spot_button.clicked.connect(self._spot_game)
        tools_layout.addWidget(self.spot_button)
        self.order_input = QLineEdit(); self.order_input.setPlaceholderText("Turn order: HOST,GUEST1,GUEST2")
        tools_layout.addWidget(self.order_input)
        self.order_button = QPushButton("Set dealer reply order"); self.order_button.clicked.connect(self._set_reply_order)
        tools_layout.addWidget(self.order_button)
        self.retry_button = QPushButton("Retry pending move"); self.retry_button.clicked.connect(self._retry_move)

        self.cancel_invite_button = QPushButton("Cancel pending invitation")
        self.cancel_invite_button.clicked.connect(self._cancel_invitation)
        tools_layout.addWidget(self.cancel_invite_button)
        self.start_button = QPushButton("Start selected game"); self.start_button.clicked.connect(self._start_game)
        self.start_button.setObjectName("primaryButton")
        self.start_button.setMinimumHeight(42)
        self.start_button.hide()
        tools_layout.addStretch(1)

        self.forfeit_button = QPushButton("Forfeit game…"); self.forfeit_button.setObjectName("forfeitGame")
        self.forfeit_button.clicked.connect(self._forfeit_game); self.forfeit_button.hide()
        self.delete_button = QPushButton("Delete selected game…")
        self.delete_button.clicked.connect(self._delete_game)
        self.delete_button.setEnabled(False)
        self.delete_button.hide()
        splitter.addWidget(left)

        center = self._card("ACTIVE TABLE", "Game workspace")
        center_layout = center.layout()
        self.game_heading = QLabel("Welcome to the airwaves"); self.game_heading.setObjectName("gameTitle")
        self.game_heading.setWordWrap(True); self.game_heading.setMinimumWidth(0)
        self.game_subtitle = QLabel("Start a game or accept an invitation to take a seat."); self.game_subtitle.setObjectName("muted")
        heading_row = QHBoxLayout(); heading_row.addWidget(self.game_heading, 1)
        self.table_info_toggle = QPushButton("▾ Details" if self._table_info_compact else "▴ Compact")
        self.table_info_toggle.setObjectName("tableInfoToggle")
        self.table_info_toggle.setCheckable(True)
        self.table_info_toggle.setChecked(self._table_info_compact)
        self.table_info_toggle.setAccessibleName("Compact Active Table information")
        self.table_info_toggle.setToolTip(
            "Switch between the full table header and the compact scoreboard without resizing")
        self.table_info_toggle.toggled.connect(self._set_table_info_compact)
        heading_row.addWidget(self.table_info_toggle)
        self.result_button = QPushButton("View match result"); self.result_button.clicked.connect(self._view_result)
        self.result_button.hide(); heading_row.addWidget(self.result_button)
        self.table_menu_button = QPushButton("Table ⋯")
        self.table_menu_button.setObjectName("tableMenuButton")
        self.table_menu_button.setToolTip("Table actions and recovery")
        self.table_menu = QMenu(self.table_menu_button)
        self.table_menu_button.setMenu(self.table_menu)
        self.table_menu.setObjectName("tableActionsMenu")
        self.rules_menu_action=self.table_menu.addAction("How to play",self._show_game_guide)
        self.moves_menu_action=self.table_menu.addAction("Move history",self._show_move_history)
        self.animate_menu_action=self.table_menu.addAction("Replay last move",self._animate_last_move)
        self.replay_menu_action=self.table_menu.addAction("Visual replay",self._show_replay)
        self.table_menu.addSeparator()
        self.again_menu_action = self.table_menu.addAction("Play again", self._play_again)
        self.sync_menu_action = self.table_menu.addAction("Recover table", self._sync_selected)
        self.announce_menu_action = self.table_menu.addAction("Re-announce open table", self._announce_game)
        self.cancel_invite_menu_action = self.table_menu.addAction("Cancel invitation…", self._cancel_invite_from_table)
        self.order_menu_action = self.table_menu.addAction("Set player order…", self._order_from_table)
        self.spot_menu_action = self.table_menu.addAction("Spot game on DX Cluster…", self._spot_game)
        self.table_menu.addSeparator()
        self.forfeit_menu_action = self.table_menu.addAction("Forfeit game…", self._forfeit_game)
        self.table_menu.addSeparator()
        self.archive_menu_action = self.table_menu.addAction("Archive completed table", self._archive_selected)
        self.delete_menu_action = self.table_menu.addAction("Delete local copy…", self._delete_game)
        self.table_menu_button.hide(); heading_row.addWidget(self.table_menu_button)
        center_layout.addLayout(heading_row); center_layout.addWidget(self.game_subtitle)
        self.sync_button = QPushButton("↻  Sync / recover state"); self.sync_button.clicked.connect(self._sync_selected)
        self.sync_button.setVisible(False)
        self.table_action_row = QHBoxLayout(); self.table_action_row.setSpacing(6)
        self.turn_badge = QLabel(""); self.turn_badge.setObjectName("turnBadge")
        self.turn_badge.setWordWrap(True); self.turn_badge.setTextFormat(Qt.TextFormat.PlainText); self.turn_badge.setMinimumWidth(0); self.turn_badge.hide()
        self.turn_badge.setSizePolicy(QSizePolicy.Policy.Ignored, QSizePolicy.Policy.Preferred)
        self.table_action_row.addWidget(self.turn_badge, 1)
        self.replay_move_button=QPushButton("↻ Replay last move")
        self.replay_move_button.setObjectName("replayLastMove")
        self.replay_move_button.setToolTip("Replay the opponent's latest board move, without transmitting")
        self.replay_move_button.clicked.connect(self._animate_last_move)
        self.replay_move_button.hide()
        self.table_action_row.addWidget(self.replay_move_button)
        self.table_action_row.addWidget(self.sync_button)
        self.table_action_row.addWidget(self.retry_button)
        center_layout.addLayout(self.table_action_row)
        self.scoreboard_host = QWidget(); self.scoreboard_layout = QVBoxLayout(self.scoreboard_host)
        self.scoreboard_layout.setContentsMargins(0, 0, 0, 0)
        self.scoreboard_compact = QLabel(); self.scoreboard_compact.setObjectName("compactScoreboard")
        self.scoreboard_compact.setWordWrap(True)
        self.scoreboard_compact.hide()
        center_layout.addWidget(self.scoreboard_compact)
        center_layout.addWidget(self.scoreboard_host)
        self.board_host = QWidget(); self.board_host.setObjectName("boardHost"); self.board_layout = QVBoxLayout(self.board_host); self.board_layout.setAlignment(Qt.AlignmentFlag.AlignCenter)
        self.board_host.setSizePolicy(QSizePolicy.Policy.Expanding, QSizePolicy.Policy.Expanding)
        self.board_scroll = QScrollArea(); self.board_scroll.setObjectName("boardScroll")
        self.board_scroll.viewport().setObjectName("boardViewport")
        self.board_scroll.setFrameShape(QFrame.Shape.NoFrame)
        self.board_scroll.setWidgetResizable(True); self.board_scroll.setWidget(self.board_host)
        center_layout.addWidget(self.board_scroll, 1)
        self.accept_button = QPushButton("Accept invitation"); self.accept_button.setObjectName("primaryButton")
        self.accept_button.hide()
        self.accept_button.clicked.connect(self._accept_invite)
        self.lobby_row = QHBoxLayout()
        self.lobby_invite = QPushButton("Invite a station…"); self.lobby_invite.clicked.connect(self._invite_from_table)
        self.lobby_invite.hide()
        self.lobby_row.addWidget(self.lobby_invite)
        self.lobby_row.addWidget(self.accept_button)
        self.lobby_row.addWidget(self.join_button)
        self.lobby_row.addWidget(self.start_button)
        center_layout.addLayout(self.lobby_row)
        splitter.addWidget(center)

        right = self._card("STATION PANEL", "Players & side chat")
        right_layout = right.layout()
        self.players_label = QLabel("Stations appear here when a lobby opens."); self.players_label.setObjectName("players")
        self.players_label.setWordWrap(True); right_layout.addWidget(self.players_label)
        right_layout.addWidget(QLabel("SIDE CHAT"))
        self.chat_list = ChatListWidget(); self.chat_list.setObjectName("chatList");
        self.chat_list.setWordWrap(True); self.chat_list.setTextElideMode(Qt.TextElideMode.ElideNone)
        self.chat_list.setHorizontalScrollBarPolicy(Qt.ScrollBarPolicy.ScrollBarAlwaysOff)
        self.chat_list.setResizeMode(QListWidget.ResizeMode.Adjust); right_layout.addWidget(self.chat_list, 1)
        self.chat_list.resized.connect(self._size_chat_rows)
        chat_row = QHBoxLayout(); self.chat_input = QLineEdit(); self.chat_input.setPlaceholderText("Message · up to 150 UTF-8 bytes")
        self.chat_input.returnPressed.connect(self._send_chat)
        self.chat_send = QPushButton("Send"); self.chat_send.clicked.connect(self._send_chat)
        chat_row.addWidget(self.chat_input, 1); chat_row.addWidget(self.chat_send); right_layout.addLayout(chat_row)
        self.chat_count = QLabel("0 / 150 bytes"); self.chat_count.setObjectName("muted")
        self.chat_input.textChanged.connect(lambda text: self.chat_count.setText(f"{len(text.strip().encode('utf-8'))} / 150 bytes"))
        right_layout.addWidget(self.chat_count)
        splitter.addWidget(right)
        # Prioritize the battlefield at desktop resolutions. The side panels
        # remain resizable, while Scorched Earth itself pans inside the arena.
        splitter.setSizes([280, 795, 245])
        self.panes = (left, center, right)
        self.card_headers = tuple(
            (pane.layout().itemAt(0).widget(), pane.layout().itemAt(1).widget())
            for pane in self.panes
        )
        self.compact_tabs = QTabWidget()
        self.compact_tabs.setObjectName("compactTabs")
        self.compact_tabs.tabBar().setExpanding(True)
        self.compact_tabs.currentChanged.connect(self._on_compact_tab_changed)
        self.compact_tabs.setSizePolicy(QSizePolicy.Policy.Ignored, QSizePolicy.Policy.Expanding)
        self.layout_stack = QStackedWidget()
        self.layout_stack.addWidget(splitter)
        self.layout_stack.addWidget(self.compact_tabs)
        layout.addWidget(self.layout_stack, 1)
        foot = QHBoxLayout()
        self.footer_label = QLabel("Public radio · keep moves short, keep the good sport")
        self.footer_label.setObjectName("muted"); foot.addWidget(self.footer_label); foot.addStretch(1)
        self.mode_label = QLabel("Offline"); self.mode_label.setObjectName("modeLabel"); foot.addWidget(self.mode_label)
        layout.addLayout(foot)
        self.notification_button = QPushButton(); self.notification_button.hide()
        self.notification_button.setSizePolicy(QSizePolicy.Policy.Ignored, QSizePolicy.Policy.Fixed)
        self.notification_button.clicked.connect(self._open_notification)
        layout.addWidget(self.notification_button)
        self._notification_session = None
        self._notification_cq = False
        self._tray = QSystemTrayIcon(self.style().standardIcon(QStyle.StandardPixmap.SP_MessageBoxInformation), self)
        self._tray.setToolTip("Radio Arcade")
        self._tray.messageClicked.connect(self._open_notification)
        if QSystemTrayIcon.isSystemTrayAvailable():
            self._tray.show()

    def resizeEvent(self, event):
        super().resizeEvent(event)
        if hasattr(self, "layout_stack"):
            self._update_compact_layout()
            self._update_vertical_density()
            QTimer.singleShot(0, self._fit_naval_grid_cells)
            QTimer.singleShot(0, self._fit_sea_layout)
            QTimer.singleShot(0, self._fit_scorched_layout)

    def _set_header_brand(self, compact):
        art = self._brand_icon if compact else self._brand_logo
        if art.isNull():
            self.brand.setText("ARCADE" if compact else "RADIO ARCADE")
            return
        self.brand.setPixmap(art.scaled(
            28 if compact else 154, 28 if compact else 44,
            Qt.AspectRatioMode.KeepAspectRatio,
            Qt.TransformationMode.SmoothTransformation,
        ))

    def _update_compact_layout(self):
        compact = self.width() < 950
        narrow = self.width() < 520
        self.forfeit_button.setText("Forfeit" if narrow else "Forfeit game…")
        self.delete_button.setText("Delete" if narrow else "Delete selected game…")
        if self.engine and self.selected_id:
            try: self.sync_button.setText(self._sync_label_for_session(self.engine.session(self.selected_id)))
            except KeyError: self.sync_button.setText("↻  Resync table")
        if compact == (self.layout_stack.currentWidget() is self.compact_tabs):
            self.game_subtitle.setVisible((not compact or self.width() >= 520) and self.height() >= 800)
            self._update_vertical_density()
            return
        if compact:
            self._desktop_sizes = self.desktop_splitter.sizes()
            for pane, title in zip(self.panes, ("Games", "Table", "Chat")):
                self.compact_tabs.addTab(pane, title)
            self.layout_stack.setCurrentWidget(self.compact_tabs)
        else:
            for pane in self.panes:
                self.compact_tabs.removeTab(0)
                self.desktop_splitter.addWidget(pane)
            self.desktop_splitter.setSizes(getattr(self, "_desktop_sizes", [280, 795, 245]))
            self.layout_stack.setCurrentWidget(self.desktop_splitter)
            for pane in self.panes:
                pane.show()
        self.root_layout.setContentsMargins(*( (8, 8, 8, 8) if compact else (22, 20, 22, 18) ))
        self.root_layout.setSpacing(8 if compact else 16)
        self._set_header_brand(compact)
        self.game_subtitle.setVisible((not compact or self.width() >= 520) and self.height() >= 800)
        self.transport_label.setVisible(not compact)
        if hasattr(self, "status_pill"):
            self.status_pill.setVisible(not compact)
        if hasattr(self, "top_frame"):
            self.top_frame.layout().setContentsMargins(*( (6, 0, 6, 0) if compact else (16, 8, 16, 8) ))
            self.top_frame.setMaximumHeight(36 if compact else 16777215)
        if hasattr(self, "settings_button"):
            self.settings_button.setMaximumHeight(28 if compact else 16777215)
        if hasattr(self, "tx_toggle"):
            self.tx_toggle.setMaximumHeight(28 if compact else 16777215)
        self.status_label.setVisible(not compact)
        self.tx_activity.setVisible(not compact)
        self.settings_button.setText("⚙" if compact else "⚙  Settings")
        self.gearshift_button.setText('⚙' if compact else '⚙ '+
            (self.settings.broadcast_mode or 'Gear'))
        self.global_scores_button.setText("🏆" if compact else "🏆 Scores")
        self.global_scores_button.setToolTip("Heard-on-air Arcade Points leaderboard")
        self.global_scores_button.setMaximumHeight(28 if compact else 16777215)
        self.settings_button.setToolTip("Station settings")
        self.footer_label.setVisible(not compact)
        self.mode_label.setVisible(not compact)
        for pane, headers in zip(self.panes, self.card_headers):
            pane.layout().setContentsMargins(*( (8, 8, 8, 8) if compact and pane is self.panes[1] else
                                                (10, 10, 10, 10) if compact else
                                                (14, 14, 14, 14) if pane is self.panes[0] else
                                                (18, 18, 18, 18) ))
            pane.layout().setSpacing(4 if compact and pane is self.panes[1] else 6 if compact else 8 if pane is self.panes[0] else 13)
            for header in headers:
                header.setVisible(not compact)
        self.session_list.setMinimumHeight(50 if compact else 70)
        self.session_list.setVisible(not compact or self.session_list.count() > 0)
        self._update_vertical_density()

    def _set_table_info_compact(self, enabled: bool):
        """Manually force the vertical short-table breakpoint, never a game action."""
        self._table_info_compact = bool(enabled)
        self._ui_settings.setValue(
            f"compactTableInfo/{self.settings.callsign}", self._table_info_compact)
        self.table_info_toggle.setText("▾ Details" if enabled else "▴ Compact")
        self._update_vertical_density()
        # Board widgets can size to their new viewport on the next Qt layout.
        QTimer.singleShot(0, self._fit_naval_grid_cells)
        QTimer.singleShot(0, self._fit_sea_layout)
        QTimer.singleShot(0, self._fit_scorched_layout)

    def _update_vertical_density(self):
        """Give the game surface first claim on height as the window shrinks."""
        if not hasattr(self, "board_scroll"):
            return
        compact = self.layout_stack.currentWidget() is self.compact_tabs
        short = self.height() < 800
        tight = self.height() < 500
        dense = compact or short
        table_dense = dense or self._table_info_compact

        # Collapse the chrome first. The board remains a real viewport even in
        # a short window; oversized game content can scroll inside it.
        self.top_frame.setMaximumHeight(36 if dense else 16777215)
        self.top_frame.layout().setContentsMargins(*( (6, 0, 6, 0) if dense else (16, 8, 16, 8) ))
        self.transport_label.setVisible(not dense)
        self.status_label.setVisible(not compact)
        self.tx_activity.setVisible(not compact and self.settings.transport != "practice")
        self.footer_label.setVisible(not dense)
        self.mode_label.setVisible(not dense)
        self.game_subtitle.setVisible(not table_dense and (not compact or self.width() >= 520))
        self.game_heading.setStyleSheet(
            "font-size:16px; font-weight:750;" if tight else
            "font-size:20px; font-weight:750;" if table_dense else ""
        )
        for pane, headers in zip(self.panes, self.card_headers):
            for header in headers:
                header.setVisible(not (table_dense if pane is self.panes[1] else dense))
        center_margins = (4, 4, 4, 4) if tight else (8, 8, 8, 8) if table_dense else (18, 18, 18, 18)
        self.panes[1].layout().setContentsMargins(*center_margins)
        self.panes[1].layout().setSpacing(3 if table_dense else 13)
        self.board_scroll.setMinimumHeight(155 if table_dense else 220)
        self._fit_naval_grid_cells()
        self._apply_workspace_visibility()

        has_score = bool(self.scoreboard_compact.text())
        self.scoreboard_host.setVisible(has_score and not table_dense)
        self.scoreboard_compact.setVisible(has_score and table_dense)

    def _apply_workspace_visibility(self):
        compact = self.layout_stack.currentWidget() is self.compact_tabs
        practice = self.settings.transport == "practice"
        self.chat_toggle.setVisible(not compact)
        self.focus_toggle.setVisible(not compact)
        self.tx_toggle.setVisible(not practice or compact)
        ragtime_hosted = getattr(self, "ragtime_managed_tx", False)
        self.tx_toggle.setText(
            "TX VIA RAGTIME" if ragtime_hosted
            else "NO RF" if practice
            else "TX ENABLED" if self.settings.tx_enabled else "TX DISABLED"
        )
        self.tx_toggle.setEnabled(not practice and not ragtime_hosted)
        self.tx_toggle.blockSignals(True)
        self.tx_toggle.setChecked(not practice and self.settings.tx_enabled)
        self.tx_toggle.blockSignals(False)
        self.library_button.setEnabled(not self.settings.observer_mode and not self._creating_table)
        if not compact:
            self.panes[0].setVisible(not self._focus_mode)
            self.panes[2].setVisible(self._chat_visible and not self._focus_mode)

    def _toggle_chat(self, visible):
        self._chat_visible = visible
        if hasattr(self, "panes"):
            self._apply_workspace_visibility()

    def _toggle_focus(self, enabled):
        self._focus_mode = enabled
        if hasattr(self, "panes"):
            self._apply_workspace_visibility()

    def _library_catalog(self):
        catalog = self.engine.catalog() if self.engine else builtin_registry(load_plugins=False).catalog()
        return [g for g in catalog if "desktop" in g.clients
                and g.key != "signal-siege" and self.settings.can_offer_game(g.key)]

    def _library_select(self, key):
        index = self.game_choice.findData(key)
        if index < 0 or self.settings.observer_mode:
            return
        if not self.engine:
            QMessageBox.information(self, "Station unavailable", "Connect your station in Settings or choose local practice.")
            return
        self.game_choice.setCurrentIndex(index)
        if self.settings.transport == "practice" and key!="world-conquest":
            self._create_table(key, None, False)
            return
        if not self.settings.tx_enabled and self.settings.transport!="practice":
            QMessageBox.information(self, "TX paused", "Enable TX before creating a radio table.")
            return
        game = next((g for g in self._library_catalog() if g.key == key), None)
        if not game:
            return
        dialog = CreateTableDialog(game, self.settings, self)
        if dialog.exec() == QDialog.DialogCode.Accepted:
            self.hosted_checkbox.setChecked(dialog.hosted)
            self.peer_input.setText(dialog.peer or "")
            self._create_table(key, dialog.peer, dialog.hosted, options=dialog.options)

    def _browse_games(self):
        dialog,scroll,_=themed_scroll_dialog(self,"Choose a game",760,680)
        def selected(key):
            dialog.accept(); self._library_select(key)
        scroll.setWidget(GameLibrary(self._library_catalog(),self.settings.transport=="practice",
                                     selected,enabled=not self.settings.observer_mode))
        dialog.exec()

    def _show_game_guide(self):
        if self.engine and self.selected_id:
            session=self.engine.session(self.selected_id)
            game=self.engine.registry.by_id(session["game_id"])
            show_guide(self,game.key,game.name)

    def _show_arcade_scores(self):
        dialog,_,body=themed_scroll_dialog(self,"Heard high scores",690,640)
        body.addWidget(info_label("🏆  ARCADE POINTS · COMMUNITY SCORES","gameTitle"))
        body.addWidget(info_label("Best single-match performance (0–1,000). "
                                  "Win, fewer turns, and game objectives earn points. "
                                  "Old cumulative career totals are marked Legacy. "
                                  "Heard claims are not authenticated.","muted"))
        from .solo_scoreboard import solo_challenge_lines
        solo=self.engine.arcade_solo_challenges() if self.engine else []
        scores=self.engine.arcade_leaderboard() if self.engine else []
        if solo:
            body.addWidget(info_label("🎯  SOLO CHALLENGES · YOUR BEST VS BEST HEARD", "gameTitle"))
        for challenge in solo:
            game_id=challenge["game_id"]
            try:
                title=self.engine.registry.by_id(game_id).name
            except (ValueError, KeyError):
                title="Globus Geography" if game_id==19 else f"Game #{game_id}"
            body.addWidget(info_label(title,"gameTitle"))
            own_line,heard_line,target=solo_challenge_lines(challenge)
            body.addWidget(info_label(own_line))
            body.addWidget(info_label(heard_line))
            body.addWidget(info_label(target,"muted"))
            if challenge.get("heard_best"):
                body.addWidget(info_label("Other-station callsigns are unverified claims.","muted"))
        solo_ids={row["game_id"] for row in solo}
        scores=[score for score in scores if score["game_id"] not in solo_ids]
        if scores and solo:
            body.addWidget(info_label("OTHER GAME HIGH SCORES", "gameTitle"))
        if not scores and not solo:
            body.addWidget(info_label("No scores yet · finish a match or hear a score postcard.","muted"))
        for pos,score in enumerate(scores,1):
            try:
                game=self.engine.registry.by_id(score["game_id"])
                title=game.name
                glyph=GAME_GLYPHS.get(game.key,"✦")
            except (KeyError,ValueError):
                title="Globus Geography" if score['game_id']==19 else f"Game #{score['game_id']}"
                glyph="🌐" if score['game_id']==19 else "✦"
            version=score.get("scoring_version",1)
            metrics=score.get("metrics") or {}
            note=(f" · {metrics['result']} · {metrics['turns']} rounds/moves · "
                  f"pace {metrics['pace']} + skill {metrics['technique']}"
                  if version==2 and metrics.get("turns") else
                  f" · {metrics.get('difficulty','Solo')} · {metrics.get('rounds',10)} locations · "
                  f"avg {metrics.get('avg_km','—')} km" if version==2 and score['game_id']==19 else "")
            body.addWidget(info_label(f"{pos:02d}  {glyph}  {score['player']} · {title}  "
                                      f"{score['score']:,} {'/ 1,000 Best' if version==2 else 'Legacy career'} "
                                      +("· Witnessed" if score["source"]=="witnessed" else "· Heard claim")
                                      +note))
        if (self.engine and not self.settings.observer_mode and
                self.settings.transport=="broadcast" and self.settings.tx_enabled):
            gossip=QPushButton("📡 Share one score postcard (RF)")
            feedback=info_label("Shares local/received game high scores, not Arcade Live event points.","muted")
            def share():
                gossip.setEnabled(False)
                feedback.setText("Submitting score postcard…")
                def done(sent):
                    gossip.setEnabled(True)
                    feedback.setText("One score postcard submitted to Data2G · RF reception unconfirmed." if sent else "Postcard was not submitted.")
                def failed(error):
                    gossip.setEnabled(True)
                    feedback.setText(str(error))
                self._run(lambda:self.engine.send_score_gossip(explain=True),done,failed)
            gossip.clicked.connect(share)
            body.addWidget(gossip)
            body.addWidget(feedback)
        if self.engine:
            cluster=QPushButton("🌍 Report known bests to DX Cluster (internet)")
            cluster.setEnabled(bool(self.settings.dx_cluster_url))
            cluster.setToolTip("Configure the DX Cluster URL in Settings. Manual HTTPS upload only; no RF.")
            cluster.clicked.connect(self._report_world_scores)
            body.addWidget(cluster)
        body.addStretch(1)
        dialog.exec()

    def _report_world_scores(self):
        if not self.engine or not self.settings.dx_cluster_url:
            QMessageBox.information(self,"DX Cluster","Configure a DX Cluster URL in Settings first.")
            return
        from .dx_cluster import build_score_report,post_score_report
        try:report=build_score_report(self.engine.store,self.engine.callsign)
        except ValueError as exc:
            QMessageBox.warning(self,"DX Cluster",str(exc));return
        if not report["scores"]:
            QMessageBox.information(self,"DX Cluster","No best scores to report yet.");return
        answer=QMessageBox.question(self,"Share world scoreboard bests?",
            f"Report {len(report['scores'])} locally known bests to your DX Cluster website?\n\n"
            "Original player callsigns and your reporting callsign will be public. "
            "Claims are unverified; no RF transmission.")
        if answer != QMessageBox.StandardButton.Yes:return
        self._run(partial(post_score_report,self.settings.dx_cluster_url,report),
                  lambda result: QMessageBox.information(self,"DX Cluster",
                      f"Accepted {result.get('accepted',0)} newer bests "
                      f"({len(report['scores'])} submitted)."))

    def _cancel_score_gossip(self):
        if self.engine:
            self.engine.cancel_score_gossip()
        self._refresh_tx_phase()

    def _refresh_tx_phase(self):
        if not hasattr(self,"tx_phase_progress"):
            return
        if self.settings.transport=="practice":
            label="Local · no RF";mode="idle"
        elif not self.settings.tx_enabled and not getattr(self,"ragtime_managed_tx",False):
            label="TX paused";mode="idle"
        elif getattr(self,"_tx_in_handoff",False):
            label="Submitting to modem";mode="busy"
        elif self.engine and any(row.get("has_pending_action") for row in self.engine.sessions()):
            label="Awaiting move confirmation";mode="busy"
        elif time.monotonic()-getattr(self,"_tx_last_handoff",-1e6)<3:
            label="Submitted to modem";mode="sent"
        else:
            label="RF idle";mode="idle"
        self.tx_phase_label.setText(label)
        if mode=="busy":self.tx_phase_progress.setRange(0,0)
        else:
            self.tx_phase_progress.setRange(0,100)
            self.tx_phase_progress.setValue(100 if mode=="sent" else 0)
        self.tx_phase_progress.setToolTip(label+" · Not a measured on-air percentage")
        gossip=self.engine.score_gossip_status() if self.engine else {"status":"idle"}
        counting=gossip["status"]=="countdown"
        self.gossip_countdown_label.setVisible(counting)
        self.gossip_cancel_button.setVisible(counting)
        if counting:
            self.gossip_countdown_label.setText(f"Score gossip in {gossip['seconds_remaining']}s")
            if not self._gossip_ui_timer.isActive():self._gossip_ui_timer.start(1000)
        else:
            self._gossip_ui_timer.stop()

    def _show_history(self):
        dialog,_,body=themed_scroll_dialog(self,"Match history",680,650)
        history=match_history(self.engine.sessions() if self.engine else [],self.settings.callsign,
                              observer=self.settings.observer_mode)
        body.addWidget(info_label("Match history","gameTitle"))
        body.addWidget(info_label("Local saved results · "+("Practice" if self.settings.transport=="practice" else "Radio")+
                                 (" · Receive-only" if self.settings.observer_mode else " · "+self.settings.callsign),"muted"))
        totals=history["totals"]
        body.addWidget(info_label(f"{totals['played']} played   ·   {totals['wins']} wins   ·   {totals['losses']} losses   ·   {totals['draws']} draws","cardTitle"))
        for name,group in history["by_game"].items():
            body.addWidget(info_label(f"{name} — {group['wins']}W / {group['losses']}L / {group['draws']}D"))
        body.addWidget(info_label("Completed matches","cardTitle"))
        if not history["matches"]:
            body.addWidget(info_label("Finish a match to see it here.","muted"))
        for record in history["matches"]:
            card=QFrame();card.setObjectName("libraryCard");card.setAttribute(Qt.WidgetAttribute.WA_StyledBackground,True)
            col=QVBoxLayout(card)
            col.addWidget(info_label(record["game"]+" · "+record["outcome"],"cardTitle"))
            date=datetime.fromtimestamp(record["updated"]).strftime("%Y-%m-%d %H:%M") if record["updated"] else "Unknown date"
            col.addWidget(info_label(" / ".join(record["players"])+" · "+date+" · rev "+str(record["revision"]),"muted"))
            if record["archived"]:
                col.addWidget(info_label("Archived · hidden from active tables","muted"))
            button=QPushButton("Restore to tables" if record["archived"] else "View table")
            def view_table(_=False,sid=record["id"],archived=record["archived"]):
                if archived:
                    self._run(partial(self.engine.archive_game,sid,False),
                              lambda _: (setattr(self,"selected_id",sid),self._refresh_sessions()))
                else:
                    self.selected_id=sid;self._refresh_sessions()
                dialog.accept()
                if self.layout_stack.currentWidget() is self.compact_tabs:self.compact_tabs.setCurrentIndex(1)
            button.clicked.connect(view_table);col.addWidget(button);body.addWidget(card)
        body.addWidget(info_label("Archived matches remain in your statistics. Deleting a saved match permanently removes its record.","muted"))
        body.addStretch(1);dialog.exec()

    def _animate_last_move(self, *, cue=None, force=True):
        if not self.engine or not self.selected_id:
            return
        if cue is None:
            cue=self.engine.session(self.selected_id).get("last_action_cue")
        if not cue:
            return
        key=(self.selected_id,cue["revision"])
        if not force and self._move_cue_seen.get(self.selected_id)==key:
            return
        self._move_cue_seen[self.selected_id]=key
        kind=cue["kind"]
        idxs=cue["indices"]
        index=idxs[len(idxs)//2] if idxs else -1
        if kind in ("battleship-classic","sea-warfare"):
            name=f"navalIncoming{index}" if cue.get("board")=="incoming" else f"navalEnemy{index}"
        elif kind=="tic-tac-toe":name=f"boardCell{index}"
        elif kind=="connect-four":name=f"connectFourCell{index}"
        elif kind=="open-word-tiles":name=f"wordCell{index}"
        elif kind=="hexxagon":name=f"hexCell{index}"
        elif kind=="nim":name=f"pileRow{index}"
        elif kind=="uno":name="unoUpcard"
        elif kind=="poker":name="pokerTable"
        elif kind=="world-conquest":name="worldMapView"
        else:name=""
        target=self.board_host.findChild(QWidget,name) if name else None
        if target and target.isVisible():
            self.board_scroll.ensureWidgetVisible(target,60,60)
        else:target=None
        if self._last_move_ripple is not None:
            from shiboken6 import isValid
            if isValid(self._last_move_ripple):
                self._last_move_ripple.close()
                self._last_move_ripple.deleteLater()
        actor=cue["actor"]
        outcome=cue["outcome"]
        if kind in ("battleship-classic","sea-warfare"):
            text=f"{actor}: " + ("MISS · white splash" if outcome=="miss" else
                 "HIT · red splash" if outcome=="hit" else
                 "SUNK · red splash" if outcome=="sunk" else "Incoming shot")
        else:
            text=f"{actor}: {cue['description']}"
        if cue.get("details"):
            text += " · " + " · ".join(cue["details"])
        self._last_move_ripple=MoveRipple(self.board_scroll.viewport(),target,text,outcome)

    def _show_replay(self):
        if not self.engine or not self.selected_id:return
        from .replay_canvas import replay_pixmap
        sid=self.selected_id
        session=self.engine.session(sid)
        frames=self.engine.replay_frames(sid)
        dialog,_,body=themed_scroll_dialog(self,"Replay · "+session["game"],710,600)
        body.addWidget(info_label("Visual replay","gameTitle"))
        info=info_label("","muted");body.addWidget(info)
        canvas=QLabel();canvas.setObjectName("replayBoard");canvas.setAlignment(Qt.AlignmentFlag.AlignCenter)
        body.addWidget(canvas)
        controls=QHBoxLayout()
        previous=QPushButton("◀ Previous");next_step=QPushButton("Next ▶")
        play=QPushButton("Play")
        position=QSlider(Qt.Orientation.Horizontal);position.setObjectName("replayPosition")
        position.setRange(0,max(0,len(frames)-1))
        controls.addWidget(previous);controls.addWidget(play);controls.addWidget(next_step)
        body.addLayout(controls);body.addWidget(position)
        tip=info_label("Only saved public board snapshots are displayed. Historical gaps stay visible; private fleet placements are never exposed.","muted")
        body.addWidget(tip)
        timer=QTimer(dialog);timer.setInterval(900)
        def show(index):
            if not frames:
                info.setText("No saved board snapshots for this match.");canvas.clear();return
            frame=frames[index]
            info.setText(f"Revision {frame['revision']} · {frame['actor'] or 'Game'} · {frame['description']}"
                         + (f"   ·   {index+1}/{len(frames)} snapshots"))
            canvas.setPixmap(replay_pixmap(frame["view"],width=620,height=370))
        def tick():
            if position.value()>=position.maximum():
                timer.stop();play.setText("Play")
            else:position.setValue(position.value()+1)
        def toggle():
            if timer.isActive():timer.stop();play.setText("Play")
            else:
                if position.value()==position.maximum():position.setValue(0)
                timer.start();play.setText("Pause")
        previous.clicked.connect(lambda:position.setValue(max(position.minimum(),position.value()-1)))
        next_step.clicked.connect(lambda:position.setValue(min(position.maximum(),position.value()+1)))
        play.clicked.connect(toggle)
        position.valueChanged.connect(show)
        position.setEnabled(bool(frames))
        play.setEnabled(len(frames)>1)
        show(0)
        dialog.exec()
        timer.stop()

    def _show_move_history(self):
        if not self.engine or not self.selected_id:return
        session=self.engine.session(self.selected_id)
        moves=self.engine.move_history(self.selected_id)
        dialog,_,body=themed_scroll_dialog(self,"Move history · "+session["game"],560,580)
        body.addWidget(info_label("Move history","gameTitle"))
        body.addWidget(info_label("Committed actions only · "+str(len(moves))+" of "+str(session["revision"])+" revisions available","muted"))
        previous=0
        for m in moves:
            if m["revision"]>previous+1:
                body.addWidget(info_label(f"Revisions {previous+1}–{m['revision']-1} not recorded","muted"))
            body.addWidget(info_label(f"{m['revision']}. {m['actor']} · {m['description']}"))
            previous=m["revision"]
        if previous<session["revision"]:
            body.addWidget(info_label(f"Revisions {previous+1}–{session['revision']} not recorded","muted"))
        if not moves:body.addWidget(info_label("No recorded moves yet.","muted"))
        body.addStretch(1);dialog.exec()

    def _start_practice(self):
        if self._connecting:
            return
        self.settings.transport = "practice"
        self.settings.observer_mode = False
        if not self.settings.callsign:
            self.settings.callsign = "PLAYER"
        # Do not overwrite a saved Data2G transport on disk when temporarily
        # falling back to offline practice from a disconnected launch.
        self.chat_toggle.setChecked(False)
        self.selected_id = None
        self._table_list_initialized = False
        self._update_new_game_mode()
        self._update_cq_visibility()
        self.connect_service()

    def _fit_naval_grid_cells(self):
        if not hasattr(self, "board_scroll"):
            return
        view_width = self.board_scroll.viewport().width()
        sea_pair = self.board_scroll.findChild(QWidget, "seaBoards")
        usable = max(200, (view_width - 40) // 2 if sea_pair and self.width() >= 1180 else view_width - 26)
        cell_size = max(18, min(28, (self.board_scroll.viewport().height() - 110) // 11,
                                (usable - 16) // 11))
        grids = set()
        for button in self.board_scroll.findChildren(QPushButton):
            if button.property("adaptiveRadarCell"):
                button.setFixedSize(cell_size, cell_size)
                grids.add(button.parentWidget())
        for label in self.board_scroll.findChildren(QLabel):
            if label.property("radarColumn"):
                label.setFixedSize(cell_size, max(12, cell_size - 8))
            elif label.property("radarRow"):
                label.setFixedSize(max(12, cell_size - 8), cell_size)
        for sprite in self.board_scroll.findChildren(QLabel, "navalShipSprite"):
            from PySide6.QtGui import QPixmap
            name=sprite.property("spriteName")
            if not name or not sprite.parentWidget():
                continue
            grid=sprite.parentWidget().layout()
            if grid is None:continue
            index=grid.indexOf(sprite)
            if index<0:continue
            row,col,rowspan,colspan=grid.getItemPosition(index)
            vertical=rowspan>1
            length=rowspan if vertical else colspan
            span=length*cell_size+(length-1)*grid.spacing()
            size=(cell_size,span) if vertical else (span,cell_size)
            if (sprite.width(),sprite.height())==size:continue
            art=QPixmap(str(Path(__file__).with_name("web_assets")/name))
            if art.isNull():continue
            sprite.setFixedSize(*size)
            sprite.setPixmap(art.scaled(*size,Qt.AspectRatioMode.IgnoreAspectRatio,
                                        Qt.TransformationMode.SmoothTransformation))
        for board in grids:
            if board.layout():
                board.layout().invalidate()
                board.layout().activate()
            board.adjustSize()

    @staticmethod
    def _card(kicker: str, title: str) -> QFrame:
        frame = QFrame(); frame.setObjectName("card")
        box = QVBoxLayout(frame); box.setContentsMargins(18, 18, 18, 18); box.setSpacing(13)
        label = QLabel(kicker); label.setObjectName("eyebrow"); box.addWidget(label)
        heading = QLabel(title); heading.setObjectName("cardTitle"); box.addWidget(heading)
        return frame

    def _update_new_game_mode(self, *_args):
        practice = self.settings.transport == "practice"
        self.hosted_checkbox.setVisible(self.settings.transport == "broadcast")
        hosted = self.hosted_checkbox.isChecked() and not practice
        self.peer_input.setVisible(not practice and not hosted)
        self.create_hint.setText(
            "LOCAL PRACTICE  ·  Play against the computer. No radio required."
            if practice else
            "OPEN BROADCAST  ·  Act as dealer. Other stations can discover and join."
            if hosted else
            "DIRECT TABLE  ·  Invite a callsign now or add a station after creating."
        )
        if hasattr(self, "new_button"):
            self.new_button.setText("▶  Start local match" if practice else "✦  Open broadcast table" if hosted else "＋  Create table")

    def _apply_style(self):
        self.setStyleSheet("""
            QWidget#root {
                background: qradialgradient(cx:0.5, cy:0, radius: 1.2, fx:0.5, fy:0, stop:0 #21163b, stop:0.45 #0d0d18, stop:1 #050509);
                color: #f5f7ff;
                font-family: 'Space Grotesk', 'Inter', 'Segoe UI', sans-serif;
                font-size: 13px;
            }
            QFrame#topbarFrame {
                background: qlineargradient(x1:0, y1:0, x2:0, y2:1, stop:0 #1d1d32, stop:1 #141424);
                border: 1px solid rgba(146, 146, 174, 0.16);
                border-radius: 14px;
            }
            QMenu { background:#141424; color:#e2e8f0; border:1px solid #4e376f; padding:5px; }
            QMenu::item { padding:9px 18px; border-radius:5px; }
            QMenu::separator { height:1px; background:#4e376f; margin:4px 8px; }
            QMenu::item:selected { background:#352658; color:#ffffff; }
            QMenu::item:disabled { color:#64748b; }
            QFrame#statusPill {
                background: rgba(255, 255, 255, 0.04);
                border: 1px solid rgba(255, 255, 255, 0.08);
                border-radius: 16px;
            }
            QFrame#card {
                background: qlineargradient(x1:0, y1:0, x2:0, y2:1, stop:0 #141424, stop:1 #0d0d18);
                border: 1px solid rgba(146, 146, 174, 0.14);
                border-radius: 18px;
            }
            QLabel#brand {
                color: #ffffff;
                font-size: 19px;
                font-weight: 800;
                letter-spacing: 1.5px;
            }
            QLabel#eyebrow {
                color: #00f5ff;
                font-size: 10px;
                font-weight: 800;
                letter-spacing: 1.8px;
            }
            QLabel#cardTitle {
                color: #ffffff;
                font-size: 18px;
                font-weight: 700;
                letter-spacing: -0.3px;
            }
            QLabel#gameTitle {
                color: #ffffff;
                font-size: 28px;
                font-weight: 800;
                letter-spacing: -0.5px;
            }
            QLabel#muted {
                color: #9292ae;
                font-size: 12px;
            }
            QLabel#statusText {
                color: #cbd5e1;
                font-size: 11px;
                font-weight: 600;
            }
            QLabel#statusDot {
                font-size: 14px;
                font-weight: 800;
            }
            QLabel#turnBadge {
                background: qlineargradient(x1:0, y1:0, x2:1, y2:0, stop:0 #0f2b26, stop:1 #081d1a);
                color: #00f5ff;
                border: 1px solid rgba(0, 245, 255, 0.35);
                border-radius: 10px;
                padding: 5px 9px;
                font-weight: 750;
                font-size: 11px;
            }
            QLabel#turnBadge[turn="mine"] {
                background: qlineargradient(x1:0, y1:0, x2:1, y2:0, stop:0 #043d34, stop:1 #065548);
                color: #00f5ff;
                border: 1px solid #00f5ff;
            }
            QLabel#turnBadge[turn="waiting"] {
                background: qlineargradient(x1:0, y1:0, x2:1, y2:0, stop:0 #3d2305, stop:1 #4d2d07);
                color: #fbbf24;
                border: 1px solid #f59e0b;
            }
            QLabel#turnBadge[turn="alert"] {
                background: qlineargradient(x1:0, y1:0, x2:1, y2:0, stop:0 #420b16, stop:1 #520f1d);
                color: #fb7185;
                border: 1px solid #f43f5e;
            }
            QLabel#turnBadge[turn="finished"] {
                background: qlineargradient(x1:0, y1:0, x2:1, y2:0, stop:0 #251247, stop:1 #32185e);
                color: #c084fc;
                border: 1px solid #a855f7;
            }
            QLabel#players {
                background: #0d0d18;
                color: #cbd5e1;
                border: 1px solid #1a283a;
                border-radius: 12px;
                padding: 12px 14px;
                font-family: monospace, -apple-system, sans-serif;
                font-size: 12px;
                line-height: 1.6;
            }
            QLabel#compactScoreboard {
                background: #0c1825;
                color: #7dd3fc;
                border: 1px solid rgba(56, 189, 248, 0.25);
                border-radius: 8px;
                padding: 7px 12px;
                font-size: 11px;
                font-weight: 600;
            }
            QLabel, QCheckBox { color: #d7dfeb; }
            QPushButton {
                background: qlineargradient(x1:0, y1:0, x2:0, y2:1, stop:0 #1a2638, stop:1 #1d1d32);
                color: #e2e8f0;
                border: 1px solid rgba(146, 146, 174, 0.2);
                border-radius: 9px;
                padding: 8px 14px;
                font-weight: 600;
                font-size: 12px;
            }
            QPushButton:hover {
                background: qlineargradient(x1:0, y1:0, x2:0, y2:1, stop:0 #23334a, stop:1 #192537);
                border-color: rgba(0, 245, 255, 0.45);
                color: #ffffff;
            }
            QPushButton:pressed {
                background: #0e1520;
                border-color: #00f5ff;
            }
            QPushButton#forfeitGame {
                color: #fca5a5;
                background: rgba(239, 68, 68, 0.1);
                border: 1px solid rgba(239, 68, 68, 0.32);
            }
            QPushButton#forfeitGame:hover {
                background: rgba(239, 68, 68, 0.22);
                border-color: #f87171;
                color: #ffffff;
            }
            QPushButton#txToggle {
                background: #141d2a;
                color: #64748b;
                border: 1px solid #233145;
                border-radius: 9px;
                padding: 6px 14px;
                font-weight: 700;
            }
            QPushButton#txToggle:checked {
                background: qlineargradient(x1:0, y1:0, x2:1, y2:0, stop:0 #059669, stop:1 #10b981);
                color: #ffffff;
                border: 1px solid #34d399;
                font-weight: 800;
            }
            QPushButton:disabled {
                color: #475569;
                background: #0e141f;
                border-color: #182230;
            }
            QPushButton#primaryButton {
                color: #02201d;
                font-weight: 800;
                font-size: 13px;
                background: qlineargradient(x1:0, y1:0, x2:1, y2:0, stop:0 #00f5ff, stop:1 #a9dfff);
                border: none;
                border-radius: 10px;
                padding: 9px 18px;
            }
            QPushButton#primaryButton:disabled { background:#1d2b39; color:#8b9db0; border:1px solid #34495e; }
            QPushButton#primaryButton:hover:enabled {
                background: qlineargradient(x1:0, y1:0, x2:1, y2:0, stop:0 #75fbff, stop:1 #c5eaff);
                color: #011412;
            }
            QPushButton#primaryButton:pressed:enabled {
                background: #54cadc;
            }
            QLineEdit, QComboBox, QSpinBox {
                background: #0d0d18;
                color: #f5f7ff;
                border: 1px solid #30304a;
                border-radius: 8px;
                padding: 8px 10px;
                selection-background-color: #00f5ff;
                selection-color: #02201d;
                font-size: 12px;
            }
            QLineEdit:hover, QComboBox:hover, QSpinBox:hover {
                border-color: rgba(146, 146, 174, 0.35);
            }
            QLineEdit:focus, QComboBox:focus, QSpinBox:focus {
                border: 1px solid #00f5ff;
                background: #0c1420;
            }
            QComboBox QAbstractItemView {
                background: #0f1724;
                color: #f5f7ff;
                border: 1px solid #23344a;
                border-radius: 8px;
                padding: 4px;
                selection-background-color: #173248;
                selection-color: #00f5ff;
            }
            QListWidget { background:transparent; border:0; outline:0; }
            QScrollArea#toolsScroll, QWidget#toolsViewport, QScrollArea#boardScroll, QWidget#boardViewport,
            QWidget#toolsContent, QWidget#boardHost { background:transparent; border:0; }
            QWidget#scorchedHost, QWidget#scorchedMapColumn,
            QWidget#scorchedViewport, QWidget#scorchedControlsViewport,
            QScrollArea#battlefieldScroll, QScrollArea#scorchedControlsScroll { background:#0d0d18; border:0; }
            QWidget#scorchedControls { background:#0c1522; border:1px solid rgba(100,160,240,0.14); border-radius:14px; }
            QSlider#scorchedAngle::groove:horizontal, QSlider#scorchedPower::groove:horizontal {
                height: 6px;
                background: #060b13;
                border: 1px solid #1e2c3e;
                border-radius: 3px;
            }
            QSlider#scorchedAngle::sub-page:horizontal, QSlider#scorchedPower::sub-page:horizontal {
                background: qlineargradient(x1:0, y1:0, x2:1, y2:0, stop:0 #0284c7, stop:1 #00f5ff);
                border-radius: 3px;
            }
            QSlider#scorchedAngle::handle:horizontal, QSlider#scorchedPower::handle:horizontal {
                background: #ffffff;
                border: 2px solid #00f5ff;
                width: 14px;
                margin-top: -5px;
                margin-bottom: -5px;
                border-radius: 7px;
            }
            QSlider#scorchedAngle::handle:horizontal:hover, QSlider#scorchedPower::handle:horizontal:hover {
                background: #00f5ff;
                border: 2px solid #ffffff;
            }
            QPushButton#scorchedFire {
                background: qlineargradient(x1:0, y1:0, x2:1, y2:0, stop:0 #e11d48, stop:1 #f43f5e);
                color: #ffffff;
                font-size: 13px;
                font-weight: 800;
                border: 1px solid #fda4af;
                border-radius: 10px;
                padding: 10px 14px;
                letter-spacing: 0.5px;
            }
            QPushButton#scorchedFire:hover {
                background: qlineargradient(x1:0, y1:0, x2:1, y2:0, stop:0 #f43f5e, stop:1 #fb7185);
                border-color: #ffffff;
            }
            QPushButton#scorchedFire:disabled {
                background: #18121a;
                color: #4b3644;
                border-color: #271a23;
            }
            QPushButton#scorchedReplay {
                background: qlineargradient(x1:0, y1:0, x2:1, y2:0, stop:0 #132235, stop:1 #1e334d);
                color: #38bdf8;
                border: 1px solid rgba(56, 189, 248, 0.4);
                border-radius: 8px;
                font-weight: 700;
                padding: 7px 12px;
            }
            QPushButton#scorchedReplay:hover {
                background: #38bdf8;
                color: #0c1825;
            }
            QListWidget::item { padding:10px 10px; margin:2px 0; border-radius:9px; color:#abb8ca; }
            QListWidget::item:selected { background:#162c3e; color:#7dd3fc; }
            QListWidget::item:hover { background:#141f2e; }
            QListWidget#sessionList::item { padding:0; margin:4px 0; border-radius:11px; border:1px solid transparent; background:rgba(255,255,255,0.02); }
            QListWidget#sessionList::item:hover { background:rgba(255,255,255,0.045); border:1px solid rgba(100,160,240,0.2); }
            QListWidget#sessionList::item:selected { background:qlineargradient(x1:0,y1:0,x2:1,y2:0,stop:0 #242043,stop:1 #141424); border:1px solid rgba(0,245,196,0.38); border-left:3px solid #00f5ff; }
            QWidget#sessionCardWidget { background:transparent; }
            QLabel#sessionGlyphIcon { background:qlineargradient(x1:0,y1:0,x2:1,y2:1,stop:0 #18283a,stop:1 #111d2c); border:1px solid rgba(0,245,196,0.25); border-radius:9px; color:#00f5ff; font-size:16px; font-weight:bold; }
            QLabel#sessionGameTitle { color:#ffffff; font-size:13px; font-weight:750; }
            QLabel#sessionPlayersLine { color:#94a3b8; font-size:11px; }
            QLabel#sessionActivityLine { color:#64748b; font-size:10px; }
            QLabel#sessionStatusBadge { color:#022c22; background:#2dd4bf; border-radius:5px; padding:2px 7px; font-size:9px; font-weight:800; letter-spacing:0.5px; }
            QLabel#sessionStatusBadge[kind="waiting"] { color:#451a03; background:#fbbf24; }
            QLabel#sessionStatusBadge[kind="resync"] { color:#4c0519; background:#fb7185; }
            QLabel#sessionStatusBadge[kind="neutral"] { color:#cbd5e1; background:#1e293b; }
            QListWidget#chatList { background:#080d16; border:1px solid #172436; border-radius:12px; outline:none; }
            QListWidget#chatList::item { padding:4px; margin:2px 0; background:transparent; border:none; color:transparent; }
            QTabWidget#compactTabs::pane { border:0; }
            QTabWidget#compactTabs QTabBar::tab { background:#141e2c; color:#94a3b8; padding:9px 14px; min-height:22px; border:1px solid #23344a; border-radius:8px; margin:2px; font-weight:600; }
            QTabWidget#compactTabs QTabBar::tab:selected { background:qlineargradient(x1:0,y1:0,x2:1,y2:0,stop:0 #043d34,stop:1 #065548); color:#00f5ff; border-color:#00f5ff; font-weight:800; }
            QSplitter::handle:horizontal { width:5px; background:transparent; }
            QSplitter::handle:horizontal:hover { background:rgba(0,245,196,0.5); border-radius:2px; }
            QScrollBar:vertical { background:transparent; width:7px; margin:2px; }
            QScrollBar::handle:vertical { background:#1e2c3e; border-radius:3px; min-height:25px; }
            QScrollBar::handle:vertical:hover { background:#00f5ff; }
            QScrollBar::add-line:vertical,QScrollBar::sub-line:vertical { height:0; }
            QScrollBar:horizontal { background:transparent; height:7px; margin:2px; }
            QScrollBar::handle:horizontal { background:#1e2c3e; border-radius:3px; min-width:25px; }
            QScrollBar::handle:horizontal:hover { background:#00f5ff; }
            QScrollBar::add-line:horizontal,QScrollBar::sub-line:horizontal { height:0; }
            QDialog#arcadeInfoDialog, QScrollArea#arcadeInfoScroll, QWidget#arcadeInfoViewport, QWidget#arcadeInfoHost, QWidget#gameLibrary { background:#0d0d18; color:#e2e8f0; border:0; }
            QFrame#libraryCard { background:#1d1d32; border:1px solid #4e376f; border-radius:10px; }
            QWidget#gameLibrary QLabel, QWidget#arcadeInfoHost QLabel { background:transparent; color:#e4edf5; }
            QWidget#gameLibrary QLabel#muted, QWidget#arcadeInfoHost QLabel#muted { color:#a9bacd; }
            QDialog { background:qlineargradient(x1:0,y1:0,x2:0,y2:1,stop:0 #1d1731,stop:1 #0d0d18); }
            QDialog#settingsDialog { background:qlineargradient(x1:0,y1:0,x2:0,y2:1,stop:0 #1d1731,stop:1 #0d0d18); color:#f5f7ff; border:1px solid rgba(100,160,240,0.2); border-radius:18px; }
            QDialog#settingsDialog QScrollArea#settingsFormScroll,
            QDialog#settingsDialog QWidget#settingsFormHost,
            QDialog#settingsDialog QScrollArea#settingsFormScroll QWidget#qt_scrollarea_viewport { background:transparent; border:0; }
            QDialog#settingsDialog QLabel { background:transparent; color:#e2e8f0; }
            QDialog#settingsDialog QLabel#muted { color:#94a3b8; }
            QDialog#settingsDialog QLineEdit, QDialog#settingsDialog QComboBox,
            QDialog#settingsDialog QSpinBox { min-height:34px; background:#0d0d18; color:#f5f7ff; border:1px solid #30304a; border-radius:7px; padding:6px 9px; selection-background-color:#00f5ff; selection-color:#02201d; }
            QDialog#settingsDialog QComboBox QAbstractItemView { background:#141424; color:#f5f7ff; selection-background-color:#352658; selection-color:#00f5ff; }
            QDialog#settingsDialog QCheckBox { color:#d7e0ec; spacing:8px; }
            QDialog#settingsDialog QCheckBox::indicator { width:18px; height:18px; }
            QLabel#dialogTitle { font-size:23px; font-weight:800; color:#ffffff; letter-spacing:-0.3px; }
            QLabel#chatLine { background:#1d1d32; border-radius:8px; padding:8px 12px; }
            QLabel#modeLabel { background:rgba(255,255,255,0.03); border:1px solid #1e2c40; border-radius:6px; padding:3px 8px; color:#94a3b8; font-size:10px; font-weight:600; }
        """)
        if self.settings.color_scheme == "daylight":
            self.setStyleSheet(self.styleSheet() + """
                QWidget#root { background:#eaf0f4; color:#17212d; }
                QDialog { background:#ffffff; color:#17212d; }
                QMenu { background:#ffffff; color:#17212d; border-color:#bccbd8; }
                QMenu::item:selected { background:#e8def6; color:#251c35; }
                QDialog#arcadeInfoDialog,QScrollArea#arcadeInfoScroll,QWidget#arcadeInfoViewport,QWidget#arcadeInfoHost,QWidget#gameLibrary { background:#f5f8fb; color:#17212d; }
                QFrame#libraryCard {background:#ffffff;border-color:#bccbd8;}
                QWidget#gameLibrary QLabel,QWidget#arcadeInfoHost QLabel {color:#1b2936;}
                QWidget#gameLibrary QLabel#muted,QWidget#arcadeInfoHost QLabel#muted {color:#52677b;}
                QDialog#settingsDialog { background:#f5f8fb; color:#17212d; }
                QDialog#settingsDialog QScrollArea#settingsFormScroll,
                QDialog#settingsDialog QWidget#settingsFormHost,
                QDialog#settingsDialog QScrollArea#settingsFormScroll QWidget#qt_scrollarea_viewport { background:#f5f8fb; border:0; }
                QDialog#settingsDialog QLabel { color:#243649; }
                QDialog#settingsDialog QLabel#muted { color:#52677b; }
                QDialog#settingsDialog QLineEdit, QDialog#settingsDialog QComboBox,
                QDialog#settingsDialog QSpinBox { background:#ffffff; color:#172431; border-color:#71859a; selection-background-color:#176f63; selection-color:#ffffff; }
                QDialog#settingsDialog QComboBox QAbstractItemView { background:#ffffff; color:#172431; selection-background-color:#176f63; selection-color:#ffffff; }
                QDialog#settingsDialog QCheckBox { color:#243649; }
                QLabel#dialogTitle { color:#1c2936; }
                QLabel#muted { color:#52677b; }
                QFrame#card { background:#ffffff; border-color:#c9d4de; }
                QLabel#brand,QLabel#gameTitle,QLabel#cardTitle,QLabel { color:#1b2936; }
                QLabel#eyebrow { color:#087d70; }
                QLabel#muted,QLabel#statusText,QLabel#modeLabel { color:#5f7080; }
                QLabel#turnBadge { background:#e0f4ef; color:#08695f; border-color:#abd9cf; }
                QLabel#players,QListWidget#chatList { background:#f2f6f8; color:#27394a; }
                QPushButton { background:#f2f5f7; color:#223243; border-color:#c4d1dc; }
                QPushButton:hover { background:#e3edf1; }
                QCheckBox { color:#243649; }
                QPushButton#primaryButton:disabled { background:#e4eaf0; color:#657689; border-color:#c4d1dc; }
                QLineEdit,QComboBox,QSpinBox { background:#ffffff; color:#1c2a38; border-color:#c3d0da; }
                QListWidget::item { color:#33485c; }
                QListWidget::item:selected { background:#d7eee9; color:#075f57; }
                QListWidget#sessionList::item:selected { background:#dcefeb; border:1px solid #76a99e; }
                QLabel#sessionGameTitle { color:#1b2936; }
                QLabel#sessionPlayersLine { color:#33485c; }
                QLabel#sessionActivityLine { color:#52677b; }
                QLabel#sessionStatusBadge { color:#0b5d49; background:#d9f0e6; }
                QLabel#sessionStatusBadge[kind="waiting"] { color:#805312; background:#faedcc; }
                QLabel#sessionStatusBadge[kind="resync"] { color:#713d00; background:#ffe6b3; }
                QLabel#sessionStatusBadge[kind="neutral"] { color:#415268; background:#e5ebf0; }
                QLabel#chatLine { background:#edf3f6; }
            """)
        elif self.settings.color_scheme == "monochrome":
            self.setStyleSheet(self.styleSheet() + """
                QMenu { background:#111111; color:#eeeeee; border-color:#888888; }
                QMenu::item:selected { background:#555555; color:#ffffff; }
                QDialog#arcadeInfoDialog,QScrollArea#arcadeInfoScroll,QWidget#arcadeInfoViewport,QWidget#arcadeInfoHost,QWidget#gameLibrary {background:#111111;color:#eeeeee;}
                QFrame#libraryCard {background:#222222;border-color:#888888;}
                QWidget#gameLibrary QLabel,QWidget#arcadeInfoHost QLabel {color:#eeeeee;}
                QWidget#gameLibrary QLabel#muted,QWidget#arcadeInfoHost QLabel#muted {color:#c4c4c4;}
                QWidget#root, QFrame#card { background:#111111; color:#eeeeee; border-color:#777777; }
                QLabel, QLabel#brand, QLabel#gameTitle, QLabel#cardTitle, QLabel#eyebrow,
                QLabel#turnBadge, QLabel#players { color:#eeeeee; background:#222222; border-color:#888888; }
                QPushButton, QPushButton#primaryButton { background:#333333; color:#ffffff; border:1px solid #aaaaaa; }
                QPushButton:disabled, QPushButton#primaryButton:disabled { background:#222222; color:#999999; }
                QCheckBox { color:#eeeeee; }
                QLineEdit, QComboBox, QSpinBox { background:#111111; color:#ffffff; border-color:#888888; }
                QListWidget::item:selected { background:#555555; color:#ffffff; }
            """)

    def _update_status(self, text: str, connected: bool):
        self.status_label.setText(text)
        self.link_dot.setToolTip(text)
        color = "#eeeeee" if self.settings.color_scheme == "monochrome" else "#61dfb8" if connected else "#e9ae65"
        self.link_dot.setStyleSheet(f"color: {color}; font-size:17px")

    def connect_service(self, *, manual: bool = False):
        if manual:
            self._auto_reconnect_attempts = 0
        if self._reconnect_timer.isActive():
            self._reconnect_timer.stop()
        if self._embedded_engine is not None:
            if self.unsubscribe:
                self.unsubscribe(); self.unsubscribe = None
            self._service_ready(self._embedded_engine)
            return
        if self.unsubscribe:
            self.unsubscribe(); self.unsubscribe = None
        if self.engine:
            self.engine.close(); self.engine = None
        self._connecting = True
        self.reconnect_button.setVisible(False)
        self._delivery_status.clear(); self._action_errors.clear(); self._move_jobs.clear()
        self.settings_button.setEnabled(False)
        self._update_status("Connecting…", False)
        self._show_session(None)
        self._apply_workspace_visibility()
        self.service_worker = ServiceWorker(self.settings, self)
        self.service_worker.ready.connect(self._service_ready)
        self.service_worker.failed.connect(self._connection_failed)
        self.service_worker.start()

    @Slot(object)
    def _service_ready(self, engine: ArcadeService):
        self._connecting = False
        self.settings_button.setEnabled(True)
        self.engine = engine
        engine.set_tx_enabled(self.settings.tx_enabled if self.settings.transport != "practice" else True)
        self._board_signature = None
        self.unsubscribe = engine.subscribe(lambda event: self._event_bridge.received.emit(event))
        offline = hasattr(engine.transport, "closed") and engine.transport.closed.is_set()
        if not offline:
            self._auto_reconnect_attempts = 0
        self.reconnect_button.setVisible(offline and self.settings.transport != "practice")
        status_text = ("Offline · reconnect in settings" if offline else "Local practice · No RF"
                       if self.settings.transport == "practice" else "Data2G ready")
        if not offline and self.settings.transport != "practice":
            status_text += " · CWID" if engine.cwid_active else " · app ID"
            if engine.identification_warning:
                status_text += " (CWID unavailable)"
        self._update_status(status_text, not offline)
        self.mode_label.setText(f"{self.settings.callsign}  ·  {'OBSERVER · RX' if self.settings.observer_mode else self.settings.transport.title()}")
        can_transmit = not self.settings.observer_mode and (self.settings.transport == "practice" or self.settings.tx_enabled)
        for control in (self.game_choice, self.hosted_checkbox, self.peer_input, self.new_button,
                        self.cq_choice, self.cq_send, self.cq_legacy, self.cq_answer, self.cq_reply_games,
                        self.invite_button, self.cancel_invite_button, self.start_button, self.chat_input,
                        self.chat_send, self.join_button, self.announce_button, self.order_input,
                        self.order_button, self.retry_button, self.connect_button,
                        self.disconnect_button):
            control.setEnabled(can_transmit)
        self.hosted_checkbox.setEnabled(can_transmit and self.settings.transport == "broadcast")
        self._update_cq_visibility()
        for control in (self.cq_choice, self.cq_send, self.cq_legacy, self.cq_answer, self.cq_reply_games):
            control.setEnabled(can_transmit and self.settings.transport == "broadcast")
        if self.settings.transport != "broadcast":
            self.hosted_checkbox.setChecked(False)
        self._update_new_game_mode()
        self.spot_button.setEnabled(not self.settings.observer_mode)
        self.sync_button.setEnabled(self.settings.transport == "practice" or self.settings.tx_enabled)
        self.connect_button.setVisible(self.settings.transport == "connected")
        self.disconnect_button.setVisible(self.settings.transport == "connected")
        self._populate_games()
        self._refresh_cq()
        self._apply_workspace_visibility()
        self._refresh_sessions()

    @Slot(bool)
    def _set_tx_enabled(self, enabled: bool):
        if getattr(self, "ragtime_managed_tx", False):
            # Embedded Arcade uses Ragtime's RF controls. Do not persist an
            # independent TX setting from its full-screen game interface.
            self.tx_toggle.blockSignals(True)
            self.tx_toggle.setChecked(bool(self.settings.tx_enabled))
            self.tx_toggle.blockSignals(False)
            self.tx_toggle.setText("TX VIA RAGTIME")
            self.tx_toggle.setEnabled(False)
            return
        if self.settings.transport == "practice":
            enabled = True
        self.settings.tx_enabled = enabled
        self.settings.save()
        self.tx_toggle.setText("NO RF" if self.settings.transport == "practice" else "TX ENABLED" if enabled else "TX DISABLED")
        can_transmit = not self.settings.observer_mode and (self.settings.transport == "practice" or enabled)
        for control in (self.game_choice, self.hosted_checkbox, self.peer_input, self.new_button,
                        self.cq_choice, self.cq_send, self.cq_legacy, self.cq_answer, self.cq_reply_games,
                        self.invite_button, self.cancel_invite_button, self.start_button, self.chat_input,
                        self.chat_send, self.join_button, self.announce_button, self.order_input,
                        self.order_button, self.retry_button, self.connect_button, self.disconnect_button):
            control.setEnabled(can_transmit)
        self.sync_button.setEnabled(self.settings.transport == "practice" or enabled)
        self.spot_button.setEnabled(not self.settings.observer_mode)
        if self.engine:
            self.engine.set_tx_enabled(enabled)
            self._show_session(self.selected_id)

    def _forfeit_game(self):
        if not self.engine or not self.selected_id:
            return
        sid = self.selected_id
        answer = QMessageBox.question(self, "Forfeit game", "Forfeit this game? This ends the table and awards the result to the other player(s).")
        if answer == QMessageBox.StandardButton.Yes:
            self._run(partial(self.engine.forfeit_game, sid))

    def _archive_selected(self):
        if not self.engine or not self.selected_id:
            return
        sid=self.selected_id
        session=self.engine.session(sid)
        if session["status"] not in ("finished","cancelled"):
            return
        def done(_):
            if self.selected_id == sid:
                self.selected_id = None
                self._preserve_empty_selection = False
                self._refresh_sessions()
        self._run(partial(self.engine.archive_game,sid),done)

    def _delete_game(self):
        if not self.engine or not self.selected_id:
            return
        answer = QMessageBox.question(self, "Delete game", "Delete this game's saved state, chat, and queued messages from this device? This does not notify other stations.")
        if answer != QMessageBox.StandardButton.Yes:
            return
        sid = self.selected_id
        def deleted(_result):
            self.selected_id = None
            self._preserve_empty_selection = True
        self._run(partial(self.engine.delete_game, sid), deleted)

    def _populate_games(self):
        catalog = (self.engine.catalog() if self.engine
                   else builtin_registry(load_plugins=False).catalog())
        current = self.game_choice.currentData()
        self.game_choice.clear()
        for game in catalog:
            if ("desktop" not in game.clients or game.key == "signal-siege"
                    or not self.settings.can_offer_game(game.key)):
                continue
            self.game_choice.addItem(f"{game.name} · {player_count_label(game)}", game.key)
        index = self.game_choice.findData(current)
        if index >= 0: self.game_choice.setCurrentIndex(index)
        selected_cq_game = self.cq_choice.currentData()
        self.cq_choice.blockSignals(True)
        self.cq_choice.clear()
        self.cq_choice.addItem("Any game", None)
        for game in catalog:
            if ("desktop" in game.clients and game.key != "signal-siege"
                    and game.max_players >= 2 and self.settings.can_offer_game(game.key)):
                self.cq_choice.addItem(game.name, game.key)
        index = self.cq_choice.findData(selected_cq_game)
        if index >= 0: self.cq_choice.setCurrentIndex(index)
        self.cq_choice.blockSignals(False)

    def _match_keys(self):
        return [g.key for g in self.engine.catalog() if "desktop" in g.clients
                and g.max_players >= 2 and self.settings.can_offer_game(g.key)] if self.engine else []

    def _open_matching(self):
        self._refresh_cq()
        self.cq_dialog.show()
        self.cq_dialog.raise_()
        self.cq_dialog.activateWindow()

    def _matching_scope_changed(self):
        self._refresh_cq()

    def _edit_reply_games(self):
        if not self.engine:
            return
        dialog = QDialog(self.cq_dialog)
        dialog.setWindowTitle("Games to answer CQs for")
        layout = QVBoxLayout(dialog)
        hint = QLabel("Only answer CQs for selected games."); layout.addWidget(hint)
        checks = []
        for game in self.engine.catalog():
            if game.key not in self._match_keys() or not 1 <= game.game_id <= 16:
                continue
            check = QCheckBox(game.name); check.setChecked(game.key in self.engine.discovery_games)
            layout.addWidget(check); checks.append((game.key, check))
        buttons = QHBoxLayout()
        cancel = QPushButton("Cancel"); cancel.clicked.connect(dialog.reject)
        save = QPushButton("Save"); save.clicked.connect(dialog.accept)
        buttons.addWidget(cancel); buttons.addWidget(save); layout.addLayout(buttons)
        if dialog.exec() == QDialog.DialogCode.Accepted:
            self.engine.set_match_preferences([key for key, check in checks if check.isChecked()])
            if not getattr(self.engine.transport, "host_managed_hands", False):
                self.settings.discovery_games = list(self.engine.discovery_games)
                self.settings.save()
            self._refresh_cq()

    def _set_matching_availability(self, enabled):
        if not self.engine:
            return
        try:
            self.engine.set_match_availability(bool(enabled))
            self._match_feedback = "Available for matching calls." if enabled else "Automatic replies off."
        except (ValueError, RuntimeError) as exc:
            self._match_feedback = str(exc)
        self._refresh_cq()

    def _matching_selection_changed(self, *_):
        self.cq_answer.setEnabled(bool(self.engine and self.engine.tx_enabled and self.cq_list.currentItem()))

    def _refresh_cq(self):
        if not self.engine:
            self.cq_send.setEnabled(False); self.cq_available.setEnabled(False)
            return
        selected = self.cq_list.currentItem()
        previous = selected.data(Qt.ItemDataRole.UserRole)["callsign"] if selected else None
        game = self.cq_choice.currentData()
        rows = self.engine.match_candidates(game, self._match_keys())
        signature = [(r["callsign"], tuple(r["game_ids"]), r["source"], r["rx_snr"]) for r in rows]
        if getattr(self, "_match_signature", None) != signature:
            self._match_signature = signature
            self.cq_list.clear()
            for row in rows:
                signal = f" · {row['rx_snr']:+.1f} dB" if row["rx_snr"] is not None else ""
                item = QListWidgetItem(f"{row['callsign']} · {row['game']} · {row['source']}{signal}")
                item.setData(Qt.ItemDataRole.UserRole, row)
                self.cq_list.addItem(item)
                if row["callsign"] == previous:
                    self.cq_list.setCurrentItem(item)
        if self.cq_list.count() and not self.cq_list.currentItem():
            self.cq_list.setCurrentRow(0)
        capable = bool(getattr(self.engine.transport, "supports_hands", False))
        chosen = self.engine.registry.by_key(game) if game else None
        hands = capable and (chosen is None or 1 <= chosen.game_id <= 16)
        self.cq_send.setEnabled(self.engine.tx_enabled)
        self.cq_legacy.setVisible(bool(getattr(self.engine.transport, "host_managed_hands", False)))
        self.cq_legacy.setEnabled(hands and self.engine.tx_enabled)
        self.cq_available.setEnabled(capable and self.engine.tx_enabled)
        self.cq_reply_games.setText("Answer CQs for… (%d)" % len(self.engine.discovery_games))
        self.cq_available.setChecked(bool(self.engine.discovery_auto_reply))
        mode = "Hands" if hands else "Classic CQ"
        count = f"{len(rows)} player{'s' if len(rows)!=1 else ''} heard" if rows else "No players heard yet"
        self.cq_status.setText(f"{mode} · {count}" + (f" · {self._match_feedback}" if self._match_feedback else ""))
        self._matching_selection_changed()

    def _call_cq(self, *, legacy=False):
        if self.engine:
            self.engine.discovery_legacy_cq = False
            self._match_feedback = "Legacy CQ requested." if legacy else "Compact CQ requested."
            self._run(partial(self.engine.call_cq, self.cq_choice.currentData(), legacy=legacy))
            self._refresh_cq()

    def _answer_cq(self):
        if not self.engine or not self.cq_list.currentItem():
            return
        from PySide6.QtWidgets import QInputDialog
        row = self.cq_list.currentItem().data(Qt.ItemDataRole.UserRole)
        callsign = row["callsign"]
        games = row["games"]
        if len(games) == 1:
            game = games[0]["key"]
        else:
            selected, accepted = QInputDialog.getItem(self, f"Invite {callsign}", "Choose a game to invite this station:", [g["name"] for g in games], 0, False)
            if not accepted:
                return
            game = next(g["key"] for g in games if g["name"] == selected)
        self._run(partial(self.engine.answer_cq, callsign, game), self._created_game)
        self.cq_dialog.close()

    def _retry_data2g_connect(self):
        if self.engine is not None or self._connecting or self.settings.transport == "practice":
            return
        self.connect_service()

    @Slot(str)
    def _connection_failed(self, error: str):
        self._connecting = False
        self.settings_button.setEnabled(True)
        self._update_status("Offline · check settings", False)
        self.mode_label.setText(error)
        self.status_pill.setToolTip(error)
        self.reconnect_button.setVisible(self.settings.transport != "practice")
        if self.settings.transport != "practice" and self._auto_reconnect_attempts < 3:
            self._auto_reconnect_attempts += 1
            self._reconnect_timer.start(4000)
        self._show_session(None)

    def _open_notification(self):
        if self._notification_cq:
            self._notification_cq = False
            self._open_matching()
            self.showNormal(); self.raise_(); self.activateWindow()
            if self.layout_stack.currentWidget() is self.compact_tabs:
                self.compact_tabs.setCurrentIndex(0)
            self.notification_button.hide()
            return
        if self._notification_session:
            self.selected_id = self._notification_session
            self._refresh_sessions()
            self.showNormal(); self.raise_(); self.activateWindow()
            self.notification_button.hide()

    def _notify_activity(self, title, body, sid):
        self._notification_cq = False
        self._notification_session = sid
        self.notification_button.setText(f"{title} · {body} · Open table")
        self.notification_button.show()
        QApplication.alert(self, 5000)
        if self._tray.isVisible():
            self._tray.showMessage(title, body, QSystemTrayIcon.MessageIcon.Information, 6000)

    def _on_event(self, event: EngineEvent):
        if not self.engine or getattr(self.engine, "_closed", False):
            return
        if event.name == "delivery" and event.session and event.data.get("kind") in ("ACTION", "COMMIT", "RESIGN"):
            records = self._delivery_status.setdefault(event.session, {})
            key = (event.data.get("sequence"), event.data.get("kind"), event.data.get("target"))
            records[key] = dict(event.data)
            newest = max((k[0] or 0 for k in records), default=0)
            for old in tuple(records):
                if (old[0] or 0) < newest - 2:
                    del records[old]
        elif event.name == "session_deleted" and event.session:
            for key in tuple(self._word_drafts):
                if key[0] == event.session: self._word_drafts.pop(key, None)
            self._scorched_camera.pop(event.session, None)
            self._battleship_drafts.pop(event.session, None)
            self._delivery_status.pop(event.session, None)
            self._action_errors.pop(event.session, None)
        from .cq_status import cq_status
        message = cq_status(event.name, event.data)
        if message is not None:
            self._match_feedback = message
        if event.name in ("cq_request","rollcall_response","rollcall_finished",
                          "rollcall_waiting","rollcall_queued","rollcall_on_air","rollcall_plain","match_availability"):
            self._refresh_cq()
        if event.name == "cq_request":
            self._notification_cq = True
            self.notification_button.setText(f"CQ · {event.data['callsign']} · {event.data['game']} · View requests")
            self.notification_button.show()
            QApplication.alert(self, 5000)
            if self._tray.isVisible():
                self._tray.showMessage("Game CQ", f"{event.data['callsign']} · {event.data['game']}",
                                       QSystemTrayIcon.MessageIcon.Information, 6000)
        elif event.name == "invitation":
            self._notify_activity("Game invitation", f"{event.data.get('sender')} · {event.data.get('game')}", event.session)
        elif event.name == "chat_message" and event.data.get("message", {}).get("sender") != self.settings.callsign:
            message = event.data["message"]
            chat_visible = ((self.layout_stack.currentWidget() is self.desktop_splitter and self.panes[2].isVisible()) or
                            (self.layout_stack.currentWidget() is self.compact_tabs and
                             self.compact_tabs.currentWidget() is self.panes[2]))
            if event.session and (event.session != self.selected_id or not chat_visible):
                self._unread_by_session[event.session] = self._unread_by_session.get(event.session, 0) + 1
                self._persist_desktop_state()
            self._notify_activity("New message", f"{message['sender']}: {message['body']}", event.session)
            if self.settings.sound_enabled:
                QApplication.beep()
        if event.name == "transmitting":
            self._tx_in_handoff=True
            self._refresh_tx_phase()
            self.tx_activity.setText(f"TX · {event.data.get('kind')} → {event.data.get('destination')} · {event.data.get('reason')}")
            message = self.tx_activity.text()
            QTimer.singleShot(6000, lambda: self.tx_activity.clear() if self.tx_activity.text() == message else None)
        elif event.name == "transmission_complete":
            self._tx_in_handoff=False
            self._tx_last_handoff=time.monotonic()
            self._refresh_tx_phase()
            QTimer.singleShot(3100,self._refresh_tx_phase)
            if self.tx_activity.text() == f"TX · {event.data.get('kind')} → {event.data.get('destination')} · {event.data.get('reason')}":
                self.tx_activity.clear()
        elif event.name == "tx_state":
            self.tx_toggle.blockSignals(True)
            self.tx_toggle.setChecked(bool(event.data.get("enabled")))
            self.tx_toggle.blockSignals(False)
            if getattr(self, "ragtime_managed_tx", False):
                self.tx_toggle.setText("TX VIA RAGTIME")
                self.tx_toggle.setEnabled(False)
            else:
                self.tx_toggle.setText("NO RF" if self.settings.transport == "practice" else "TX ENABLED" if event.data.get("enabled") else "TX DISABLED")
        if self.settings.sound_enabled and (event.name == "invitation" or
                (event.name == "session_updated" and event.data.get("committed") and
                 event.data["session"].get("current_player") == self.settings.callsign)):
            QApplication.beep()
        if event.name == "transport_status":
            status = event.data.get("status")
            self._update_status(f"Connected to {event.data.get('peer')}" if status == "connected" else "Offline · reconnect in settings" if status == "offline" else "Listening / idle", status == "connected")
        elif event.name == "chat_message":
            self._refresh_chat(event.session)
        elif event.name == "chat_delivery":
            self._refresh_chat(event.session)
        elif event.name == "opaque_state":
            self.footer_label.setText(f"Opaque game state synchronized from {event.data['sender']} · content hidden")
        elif event.name == "delivery" and event.data.get("state") == "unconfirmed":
            self.footer_label.setText("No acknowledgement yet · waiting for the other station")
        elif event.name == "transport_send_error":
            self.footer_label.setText(f"Data2G send failed · {event.data.get('error', '')}")
            if self.selected_id in self._move_jobs:
                self._action_errors[self.selected_id] = "Data2G send failed · check connection"
        elif event.name == "protocol_error":
            self.footer_label.setText(f"Ignored malformed frame · {event.data.get('error','')}")
        elif event.name == "unsupported_game":
            self.footer_label.setText(f"Unsupported game ID {event.data['game_id']} from {event.data['sender']}")
        if event.name == "session_updated" and event.data.get("committed"):
            self._action_errors.pop(event.session, None)
        self._refresh_tx_phase()
        if event.name in ("session_updated", "invitation", "delivery", "session_deleted", "chat_message", "transport_send_error"):
            self._refresh_sessions()
            if event.session and event.session == self.selected_id:
                self._show_session(event.session)

    def _refresh_sessions(self):
        if not self.engine:
            return
        selected = self.selected_id
        scroll_position = self.session_list.verticalScrollBar().value()
        self.session_list.blockSignals(True); self.session_list.clear()
        # Browse only offered games, but retain shelved games in existing tables.
        supported = {game.game_id for game in self.engine.registry.catalog()
                     if "desktop" in game.clients}
        all_sessions = [s for s in self.engine.sessions()
                        if s["game_id"] in supported and not s.get("archived")]
        query = self.session_search.text().strip().casefold()
        filter_mode = self.session_filter.currentData()
        if not self._table_list_initialized:
            self.new_game_toggle.setChecked(False)
            self._toggle_new_game_setup(self.new_game_toggle.isChecked())
            self._table_list_initialized = True
        sessions = []
        for session in all_sessions:
            pending = session.get("sync_requested_at", 0) > session.get("sync_at", 0)
            needs_sync = pending or any(word in (session.get("error") or "").lower() for word in ("missed moves", "state conflict", "awaiting snapshot", "delivery unconfirmed"))
            own_turn = not self.settings.observer_mode and session.get("current_player") == self.settings.callsign
            last = session.get("last_move") or {}
            other = next((p for p in session["players"] if p != self.settings.callsign), session["coordinator"])
            searchable = " ".join((session["game"], other, session["id"], session["status"],
                                   last.get("actor", ""), last.get("description", ""))).casefold()
            if query and query not in searchable: continue
            if filter_mode == "your-turn" and not (session["status"] == "active" and own_turn): continue
            if filter_mode == "waiting" and not (session["status"] == "active" and not own_turn and not needs_sync and not session["pending_action"]): continue
            if filter_mode == "resync" and not needs_sync: continue
            if filter_mode == "unread" and not self._unread_by_session.get(session["id"], 0): continue
            if filter_mode in ("finished","invited") and session["status"]!=filter_mode:continue
            sessions.append(session)
        def priority(s):
            pending = s.get("sync_requested_at", 0) > s.get("sync_at", 0)
            if s["status"] == "invited": return 0
            if pending: return 1
            if s["status"] == "active" and s.get("current_player") == self.settings.callsign: return 2
            if s["status"] == "active": return 3
            return 4
        sessions.sort(key=lambda s: (priority(s), -s.get("updated", 0)))
        for session in sessions:
            opponent = (" / ".join(session["players"]) or session["coordinator"]) if self.settings.observer_mode else next((p for p in session["players"] if p != self.settings.callsign), "Open lobby")
            pending = session.get("sync_requested_at", 0) > session.get("sync_at", 0)
            needs_sync = pending or any(word in (session.get("error") or "").lower() for word in ("missed moves", "state conflict", "awaiting snapshot", "delivery unconfirmed"))
            own_turn = session["status"] == "active" and not self.settings.observer_mode and session.get("current_player") == self.settings.callsign
            turn = "resync requested" if pending else "needs resync" if needs_sync else "your move" if own_turn else "waiting" if session["status"] == "active" else session["status"]
            last = session.get("last_move")
            activity = f"Last: {last['actor']} {last['description']}" if last else "No moves yet"
            unread = self._unread_by_session.get(session["id"], 0)
            status_kind = "resync" if needs_sync else "active" if own_turn else "waiting" if session["status"] == "active" or session["status"] in ("invited", "joining") else "neutral"
            activity_text = f"Last move · {last['actor']} {last['description']}" if last else "No moves yet"
            item = QListWidgetItem()
            card = SessionListCard(session["game"], turn, opponent, len(session["players"]),
                                   activity_text, unread, status_kind)
            item.setSizeHint(QSize(card.sizeHint().width(), max(card.minimumHeight(), card.sizeHint().height()) + 12))
            item.setData(Qt.ItemDataRole.AccessibleTextRole,
                         f"{session['game']}. {opponent}. {turn}. {activity_text}. {unread} unread messages.")
            item.setToolTip(card.toolTip())
            item.setData(Qt.ItemDataRole.UserRole, session["id"])
            self.session_list.addItem(item)
            self.session_list.setItemWidget(item, card)
            if session["id"] == selected:
                self.session_list.setCurrentItem(item)
        self.session_list.blockSignals(False)
        if not sessions:
            self.session_list.addItem(QListWidgetItem("No matching tables" if all_sessions else "No saved games yet"))
        self.delete_button.setEnabled(bool(self.engine and self.engine.sessions()))
        current_item = self.session_list.currentItem()
        current_id = current_item.data(Qt.ItemDataRole.UserRole) if current_item else None
        if current_id:
            self.selected_id = current_id
        elif selected and any(session["id"] == selected for session in all_sessions):
            self.selected_id = selected
        elif sessions and not self._preserve_empty_selection:
            self.session_list.blockSignals(True)
            first = next((index for index in range(self.session_list.count())
                          if self.session_list.item(index).data(Qt.ItemDataRole.UserRole)), -1)
            if first >= 0: self.session_list.setCurrentRow(first)
            self.session_list.blockSignals(False)
            current_item = self.session_list.currentItem()
            self.selected_id = current_item.data(Qt.ItemDataRole.UserRole) if current_item else None
        else:
            self.selected_id = None
        self._persist_desktop_state()
        self.session_list.verticalScrollBar().setValue(scroll_position)
        self.session_list.setVisible(self.layout_stack.currentWidget() is not self.compact_tabs or
                                     self.session_list.count() > 0)
        self._show_session(self.selected_id)

    def _select_item(self, current, _previous):
        if current and not current.data(Qt.ItemDataRole.UserRole):
            return
        if current:
            self._preserve_empty_selection = False
        self.selected_id = current.data(Qt.ItemDataRole.UserRole) if current else None
        if self.selected_id:
            self._unread_by_session.pop(self.selected_id, None)
        self._persist_desktop_state()
        self._refresh_sessions()
        self._show_session(self.selected_id)
        if current and self.layout_stack.currentWidget() is self.compact_tabs:
            self.compact_tabs.setCurrentIndex(1)

    def _toggle_new_game_setup(self, expanded: bool):
        self.tools_scroll.setVisible(expanded)
        self.new_game_toggle.setText("Game setup ▾" if expanded else "Game setup ▸")

    def _update_cq_visibility(self):
        available = self.settings.transport == "broadcast" and not self.settings.observer_mode
        self.cq_toggle.setVisible(available)
        if not available:
            self.cq_dialog.hide()

    def _persist_desktop_state(self):
        self._ui_settings.setValue(f"selectedTable/{self.settings.callsign}", self.selected_id or "")
        self._ui_settings.setValue(f"unreadTables/{self.settings.callsign}", self._unread_by_session)

    def _on_compact_tab_changed(self, index: int):
        self._size_chat_rows()
        if self.layout_stack.currentWidget() is self.compact_tabs and self.compact_tabs.widget(index) is self.panes[2] and self.selected_id:
            self._unread_by_session.pop(self.selected_id, None)
            self._persist_desktop_state()
            self._refresh_sessions()

    def _show_session(self, sid: str | None):
        session = None
        if self.engine and sid:
            try: session = self.engine.session(sid)
            except KeyError: return
            pending_sync = session.get("sync_requested_at", 0) > session.get("sync_at", 0)
            needs_sync = pending_sync or any(word in (session.get("error") or "").lower() for word in ("missed moves", "state conflict", "awaiting snapshot", "delivery unconfirmed"))
            session["resync_pending"] = needs_sync
            self._refresh_table_feedback(session)
            signature = (sid, session["status"], session["revision"], session["sequence"],
                         session["pending_action"], tuple(session["players"]), tuple(session["invited"]),
                         repr(session["view"]), repr(session.get("private_fleet")), repr(session.get("private_hits")), repr(session.get("last_move")), session.get("error"), pending_sync, self.settings.transport, self.settings.tx_enabled)
            if signature == self._board_signature:
                return
            self._board_signature = signature
        else:
            self._board_signature = None
        while self.scoreboard_layout.count():
            self.scoreboard_layout.takeAt(0).widget().deleteLater()
        score_visible = bool(session and session.get("view"))
        compact = self.layout_stack.currentWidget() is self.compact_tabs
        short = self.height() < 800
        tight = self.height() < 500
        table_dense = compact or short or self._table_info_compact
        self.scoreboard_host.setVisible(score_visible and not table_dense)
        self.scoreboard_compact.setVisible(score_visible and table_dense)
        if score_visible:
            data = scoreboard(session)
            self.scoreboard_compact.setText("  ·  ".join(
                f"{entry['player']}: {entry['value']} {entry['unit']}"
                + (f" / {entry['detail']}" if entry.get("detail") else "")
                for entry in data["entries"]))
        else:
            self.scoreboard_compact.clear()
        self.result_button.setVisible(bool(session and session["status"] == "finished"))
        if session and session.get("view"):
            self.scoreboard_layout.addWidget(Scoreboard(session))
        announce = self._completion_tracker.observe(session) if session else False
        self._clear_board()
        self.forfeit_button.hide()
        self.forfeit_menu_action.setVisible(bool(session and session["status"] == "active" and not self.settings.observer_mode))
        self.forfeit_button.setEnabled(bool(session and session["pending_action"] is None and
            (self.settings.transport == "practice" or self.settings.tx_enabled)))
        self.delete_button.setEnabled(bool(session))
        self.delete_button.hide()
        self.table_menu_button.setVisible(bool(session))
        self.archive_menu_action.setVisible(bool(session and session["status"] in ("finished","cancelled") and not session.get("archived")))
        self.again_menu_action.setVisible(bool(session and session["status"]=="finished" and not self.settings.observer_mode))
        self.again_menu_action.setEnabled(self.settings.transport=="practice" or self.settings.tx_enabled)
        cue = session.get("last_action_cue") if session else None
        can_replay=bool(cue and session["view"] and session["view"].get("kind")!="scorched-earth")
        self.replay_move_button.setVisible(can_replay)
        self.animate_menu_action.setVisible(can_replay)
        self.delete_menu_action.setEnabled(bool(session))
        self.forfeit_menu_action.setEnabled(self.forfeit_button.isEnabled())
        self.lobby_invite.hide()
        self.sync_button.hide()
        self.sync_menu_action.setVisible(False)
        for action in (self.announce_menu_action, self.cancel_invite_menu_action,
                       self.order_menu_action, self.spot_menu_action):
            action.setVisible(False)
        self.accept_button.setVisible(False); self.start_button.setVisible(False); self.invite_button.setVisible(False); self.cancel_invite_button.setVisible(False)
        self.join_button.setVisible(False); self.announce_button.setVisible(False); self.retry_button.setVisible(False)
        self.spot_button.setVisible(False)
        self.order_input.setVisible(False); self.order_button.setVisible(False)
        self.chat_list.clear()
        if not self.engine or not sid:
            self.delete_button.setEnabled(False)
            self.game_heading.setText("Game library")
            self.game_subtitle.setText("Start a game or accept an invitation to take a seat.")
            self.turn_badge.hide()
            self.turn_badge.setText("NO GAME SELECTED")
            self.turn_badge.setProperty("turn", "neutral")
            self.turn_badge.style().unpolish(self.turn_badge)
            self.turn_badge.style().polish(self.turn_badge)
            self.players_label.setText("Stations appear here when a lobby opens.")
            self.board_layout.addWidget(GameLibrary(self._library_catalog(), self.settings.transport == "practice",
                                                   self._library_select,
                                                   enabled=not self.settings.observer_mode,
                                                   parent=self.board_host))
            if not self.engine and self.settings.transport != "practice":
                practice_button = QPushButton("Play offline instead"); practice_button.setObjectName("primaryButton")
                practice_button.clicked.connect(self._start_practice)
                practice_button.setEnabled(not self._connecting)
                self.board_layout.addWidget(practice_button)
            return
        game = session["game"]; players = session["players"]
        can_transmit = not self.settings.observer_mode and (self.settings.transport == "practice" or self.settings.tx_enabled)
        for control in (self.new_button, self.peer_input, self.invite_button, self.cancel_invite_button,
                        self.start_button, self.join_button, self.announce_button, self.order_input,
                        self.order_button, self.retry_button, self.accept_button,
                        self.chat_input, self.chat_send, self.connect_button, self.disconnect_button):
            control.setEnabled(can_transmit)
        self.sync_button.setEnabled(self.settings.transport == "practice" or self.settings.tx_enabled)
        self.spot_button.setEnabled(not self.settings.observer_mode)
        self.delete_button.setEnabled(True)
        self.spot_button.setVisible(not self.settings.observer_mode and session.get("hosted", False)
                                    and session["status"] in ("lobby", "active")
                                    and session["coordinator"] == self.settings.callsign)
        self.game_heading.setText(game)
        last = session.get("last_move")
        suffix = f"  ·  last: {last['actor']} {last['description']}" if last else ""
        self.game_subtitle.setText(f"Game {sid}  ·  revision {session['revision']}  ·  {session['status'].title()}{suffix}")
        state = session["view"]
        current = session["current_player"]
        sync_available = self.settings.transport != "practice" and (self.settings.observer_mode or session["status"] in ("active", "finished"))
        self.sync_button.setVisible(sync_available)
        self.sync_menu_action.setVisible(sync_available)
        self.sync_menu_action.setText(self._sync_label_for_session(session).replace("↻  ", ""))
        self.retry_button.setVisible(not self.settings.observer_mode and session["pending_action"] is not None)
        self.sync_button.setText(self._sync_label_for_session(session))
        self.sync_button.setToolTip("Resynchronization is always available. Your moves are held until the latest table state arrives." if needs_sync else "Request or send the latest shared table state.")
        self.sync_button.setEnabled((self.settings.transport == "practice" or self.settings.tx_enabled) and not pending_sync)
        self.sync_menu_action.setEnabled(self.sync_button.isEnabled())
        self.retry_button.setText("Retry move")
        self.lobby_invite.setVisible(session["status"] == "lobby" and not session.get("hosted") and session["coordinator"] == self.settings.callsign and not self.settings.observer_mode)
        self.lobby_invite.setEnabled(can_transmit)
        self.start_button.setText("Start game")
        if not self.settings.observer_mode:
            if session["status"] == "invited":
                self.accept_button.setVisible(True)
            elif session["status"] == "lobby":
                owner = session["coordinator"] == self.settings.callsign
                if session.get("hosted"):
                    self.announce_button.setVisible(owner)
                    self.order_input.setVisible(owner)
                    self.order_button.setVisible(owner)
                    self.join_button.setVisible(not owner and self.settings.callsign not in players)
                else:
                    self.invite_button.setVisible(owner)
                    self.cancel_invite_button.setVisible(bool(session["invited"]))
                self.start_button.setVisible(owner)
                if owner:
                    game_info = self.engine.registry.by_id(session["game_id"])
                    ready = len(players) >= game_info.min_players and not session["invited"]
                    self.start_button.setEnabled(can_transmit and ready)
                    self.start_button.setToolTip("Start playing" if ready else
                                                 "Wait for pending invitations or cancel them" if session["invited"] else
                                                 f"Wait for at least {game_info.min_players} players to join")
            elif session["status"] == "joining":
                self.join_button.setVisible(bool(session.get("hosted")))
                self.join_button.setText("Retry join request")
        if session["status"] != "joining":
            self.join_button.setText("Join table")
        for action, button in ((self.announce_menu_action, self.announce_button),
                               (self.cancel_invite_menu_action, self.cancel_invite_button),
                               (self.order_menu_action, self.order_button),
                               (self.spot_menu_action, self.spot_button)):
            action.setVisible(not button.isHidden())
            action.setEnabled(button.isEnabled())
        self._refresh_table_feedback(session)
        player_lines = []
        for p in players:
            active = p == current and session["status"] == "active"
            bullet = "● " if active else "○ "
            role = "  ·  HOST" if p == session["coordinator"] else ""
            my_tag = "  (YOU)" if p == self.settings.callsign else ""
            player_lines.append(f"{bullet}{p}{role}{my_tag}")
        for p in session["invited"]:
            player_lines.append(f"◌ {p:<7}  ·  invited")
        self.players_label.setText("\n".join(player_lines) if player_lines else "No stations yet")
        if state:
            # All dice-driven games use the same compact Qt result strip.
            # It is inserted before the game surface so the last confirmed
            # result remains visible above World Conquest's tall map.
            if session.get("dice_history"):
                self.board_layout.addWidget(self._dice_results_widget(session))
            self._render_state(session)
            cue=session.get("last_action_cue")
            if cue and state.get("kind")!="scorched-earth":
                QTimer.singleShot(0, lambda sid=sid, cue=cue: self._animate_last_move(cue=cue,force=False)
                                  if self.selected_id == sid else None)
        else:
            self._render_lobby_summary(session)
        self._refresh_chat(sid)
        if announce:
            if state and state.get("kind") == "scorched-earth" and state.get("impact") and not session.get("forfeited_by"):
                self._pending_result_id = sid
                self._completion_timer.start(4500)
            elif state and state.get("kind") == "hexxagon" and not session.get("forfeited_by"):
                self._pending_result_id = sid
                self._completion_timer.start(1100)
            else:
                self._view_result()

    def _dice_results_widget(self, session):
        from .dice_events import describe_dice
        events=session.get("dice_history") or []
        latest=events[0]
        panel=QFrame();panel.setObjectName("diceResultsPanel")
        panel.setStyleSheet("""QFrame#diceResultsPanel {background:#152b3b;
          border:1px solid #496d81;border-radius:9px} QLabel {color:#ebf3f9} """)
        column=QVBoxLayout(panel);column.setContentsMargins(12,7,12,7);column.setSpacing(5)
        headline=QLabel("⚄  LAST CONFIRMED DICE · "+latest["actor"])
        headline.setObjectName("diceResultsTitle")
        headline.setStyleSheet("font-size:12px;font-weight:800;color:#f2d28b")
        column.addWidget(headline)
        event=dict(latest,rounds=latest["rounds"][-1:])
        summary=QLabel(describe_dice(event))
        summary.setObjectName("diceResultsText")
        summary.setWordWrap(True)
        summary.setTextFormat(Qt.TextFormat.PlainText)
        summary.setStyleSheet("font-size:12px;color:#dcebe9")
        column.addWidget(summary)
        if len(events)>1 or latest["total_rounds"]>1:
            history=QPushButton("⚄  View all dice rolls")
            history.setObjectName("diceHistoryButton")
            def show_history():
                dialog,_,body=themed_scroll_dialog(self,"Confirmed dice history",700,540)
                for record in events:
                    text=QLabel(describe_dice(record))
                    text.setTextFormat(Qt.TextFormat.PlainText)
                    text.setWordWrap(True)
                    body.addWidget(text)
                dialog.exec()
            history.clicked.connect(show_history)
            column.addWidget(history)
        return panel

    def _render_lobby_summary(self, session):
        host = QWidget(); layout = QVBoxLayout(host); layout.setContentsMargins(18, 12, 18, 12); layout.setSpacing(12)
        layout.setAlignment(Qt.AlignmentFlag.AlignCenter)
        status = session["status"]
        title = QLabel("Ready to play?" if status == "invited" else "Table lobby" if status in ("lobby", "joining") else "Table not active")
        title.setObjectName("gameTitle"); title.setAlignment(Qt.AlignmentFlag.AlignCenter); title.setWordWrap(True); layout.addWidget(title)
        definition = self.engine.registry.by_id(session["game_id"])
        roster = QLabel(f"{len(session['players'])} joined · {player_count_label(definition)}")
        roster.setObjectName("eyebrow"); roster.setAlignment(Qt.AlignmentFlag.AlignCenter); roster.setWordWrap(True); layout.addWidget(roster)
        for player in session["players"]:
            label = QLabel(f"●  {player}" + ("  (you)" if player == self.settings.callsign else "") + ("  ·  Host" if player == session["coordinator"] else ""))
            label.setTextFormat(Qt.TextFormat.PlainText); label.setAlignment(Qt.AlignmentFlag.AlignCenter); layout.addWidget(label)
        for player in session["invited"]:
            label = QLabel(f"○  {player} · Invitation pending"); label.setTextFormat(Qt.TextFormat.PlainText)
            label.setObjectName("muted"); label.setAlignment(Qt.AlignmentFlag.AlignCenter); layout.addWidget(label)
        if status == "lobby" and session["coordinator"] == self.settings.callsign:
            hint = "Wait for stations to join, then start when ready." if session.get("hosted") else "Invite a station. Start the game once the required players have joined."
        elif status == "joining":
            hint = "The host will begin the game after accepting players."
        elif status == "invited":
            hint = "Accept the invitation below to take your seat."
        else:
            hint = "Game state will appear here when it is available."
        label = QLabel(hint); label.setWordWrap(True); label.setObjectName("muted"); label.setAlignment(Qt.AlignmentFlag.AlignCenter); layout.addWidget(label)
        self.board_layout.addWidget(host)

    def _refresh_table_feedback(self, session):
        if not session or session["id"] != self.selected_id:
            return
        sid = session["id"]
        practice = self.settings.transport == "practice"
        outstanding = 0
        if self.engine and not getattr(self.engine, "_closed", False) and not practice and not session.get("hosted") and session.get("coordinator") == self.settings.callsign:
            outstanding = self.engine.store.count_outgoing(sid, int(Kind.COMMIT), session["sequence"])
        text, tone = table_feedback(session, self.settings.callsign, practice=practice,
                                    observer=self.settings.observer_mode, tx_enabled=self.settings.tx_enabled,
                                    submitting=sid in self._move_jobs,
                                    delivery=tuple(self._delivery_status.get(sid, {}).values()),
                                    outstanding=outstanding)
        if sid in self._action_errors:
            text, tone = self._action_errors[sid], "alert"
        self.turn_badge.setText(text); self.turn_badge.setVisible(True)
        self.turn_badge.setProperty("turn", tone)
        self.turn_badge.style().unpolish(self.turn_badge); self.turn_badge.style().polish(self.turn_badge)

    def _invite_from_table(self):
        if not self.engine or not self.selected_id:
            return
        from PySide6.QtWidgets import QInputDialog
        peer, accepted = QInputDialog.getText(self, "Invite a station", "Opponent callsign")
        if accepted and peer.strip():
            self.peer_input.setText(peer.strip().upper())
            self._invite_player()

    def _cancel_invite_from_table(self):
        if not self.engine or not self.selected_id:
            return
        from PySide6.QtWidgets import QInputDialog
        session = self.engine.session(self.selected_id)
        if not session["invited"]:
            return
        peer, ok = QInputDialog.getItem(self, "Cancel invitation", "Pending station",
                                       session["invited"], 0, False)
        if ok:
            self._run(partial(self.engine.cancel_invitation, session["id"], peer))

    def _order_from_table(self):
        if not self.engine or not self.selected_id:
            return
        from PySide6.QtWidgets import QInputDialog
        session = self.engine.session(self.selected_id)
        order, ok = QInputDialog.getText(self, "Set player order", "Station callsigns, in turn order, separated by commas",
                                        text=", ".join(session["players"]))
        if ok and order.strip():
            self._run(partial(self.engine.set_reply_order, session["id"], order))

    def _sync_label_for_session(self, session: dict) -> str:
        requested = float(session.get("sync_requested_at", 0))
        pending = requested > float(session.get("sync_at", 0))
        timed_out = pending and time.time() - requested >= 30
        if self.width() < 520:
            if pending: return "↻  Retry" if timed_out else "↻  Waiting"
            if session["coordinator"] == self.settings.callsign: return "↻  Send state"
            return "↻  Resync"
        if pending:
            return "↻  Resend resync request" if timed_out else "↻  Resync requested · waiting for table"
        if self.settings.observer_mode: return "↻  Resync table (TRANSMITS)"
        if session["coordinator"] == self.settings.callsign: return "↻  Send latest state to table"
        return "↻  Resync table"

    def _refresh_sync_retry(self):
        if not self.engine or not self.selected_id or not self.sync_button.isVisible():
            return
        try:
            session = self.engine.session(self.selected_id)
        except KeyError:
            return
        requested = float(session.get("sync_requested_at", 0))
        pending = requested > float(session.get("sync_at", 0))
        if pending:
            can_retry = time.time() - requested >= 30
            self.sync_button.setText(self._sync_label_for_session(session))
            self.sync_button.setEnabled(can_retry and (self.settings.transport == "practice" or self.settings.tx_enabled))
            self.sync_menu_action.setText(self.sync_button.text().replace("↻  ", ""))
            self.sync_menu_action.setEnabled(self.sync_button.isEnabled())

    def _finish_scorched_result(self):
        if self.isVisible() and self.selected_id == self._pending_result_id:
            self._view_result()
        self._pending_result_id = None

    def _play_again(self):
        if not self.engine or not self.selected_id or self.settings.observer_mode:
            return
        session=self.engine.session(self.selected_id)
        if session["status"]=="finished":
            key=self.engine.registry.by_id(session["game_id"]).key
            self._library_select(key)

    def _view_result(self):
        self._completion_timer.stop()
        self._pending_result_id = None
        if not self.engine or not self.selected_id:
            return
        session = self.engine.session(self.selected_id)
        if session["status"] != "finished":
            return
        if self._result_dialog:
            self._result_dialog.close()
        self._result_dialog = ResultDialog(session, self.settings, self, play_again=lambda: self._play_again() if self.selected_id == session["id"] else None)
        self._result_dialog.finished.connect(lambda: setattr(self, "_result_dialog", None))
        self._result_dialog.open()

    def _clear_board(self):
        while self.board_layout.count():
            item = self.board_layout.takeAt(0)
            widget = item.widget()
            if widget:
                widget.setParent(None)
                widget.deleteLater()

    def _render_wayfarer_adventure(self, session: dict, view: dict):
        """Compact local-first adventure UI; RF happens only on marked acts."""
        from .games.wayfarer import parse_expedition

        sid = session["id"]
        local_ok = (not self.settings.observer_mode and session["status"] == "active"
                    and session["current_player"] == self.settings.callsign)
        tx_ok = self.engine.tx_enabled and session.get("pending_action") is None
        widget = QFrame()
        widget.setObjectName("wayfarerAdventure")
        widget.setStyleSheet("""
            QFrame#wayfarerAdventure {
                background: qlineargradient(x1:0,y1:0,x2:1,y2:1,
                    stop:0 #142a30,stop:0.55 #182c37,stop:1 #262637);
                border: 1px solid #5d695f; border-radius: 18px;
            }
            QFrame#wayfarerAdventure QLabel { background: transparent; border: none; }
            QFrame#wayfarerAdventure QPushButton {
                background: #263b42; border: 1px solid #577778; border-radius: 9px;
                padding: 9px 14px; color: #e8eee4; font-weight: 700;
            }
            QFrame#wayfarerAdventure QPushButton:hover { background: #355760; border-color: #9cd6ad; }
            QFrame#wayfarerAdventure QPushButton:disabled { color: #778889; background: #1a292e; }
            QFrame#wayfarerAdventure QLineEdit {
                color: #ecf3e6; background: #101f28; border: 1px solid #59716a;
                border-radius: 9px; padding: 11px;
            }
            QFrame#wayfarerAdventure QPushButton#wayfarerHero {
                background: #b17f41; color: #161d21; border: 1px solid #eecb86;
            }
        """)
        widget.setMaximumWidth(820)
        widget.setSizePolicy(QSizePolicy.Policy.Expanding, QSizePolicy.Policy.Preferred)
        column = QVBoxLayout(widget)
        column.setContentsMargins(22, 17, 22, 18)
        column.setSpacing(10)

        eyebrow = QLabel("✦  W A Y F A R E R    /    T H E   L O S T   R O A D")
        eyebrow.setStyleSheet("color:#e8c58d; font-size:11px; font-weight:800;")
        column.addWidget(eyebrow)

        title = QLabel("⌁  " + view.get("room", "Unknown passage").title())
        title.setStyleSheet("font-size:28px; font-weight:800; color:#fff0cc;")
        column.addWidget(title)

        description = QLabel(view.get("description", "A quiet path winds ahead."))
        description.setWordWrap(True)
        description.setStyleSheet("font-size:15px; color:#d2dfd7; line-height:1.5;")
        column.addWidget(description)

        journal = view.get("journal") or {}
        pending = view.get("pending_count", 0)
        pos = view.get("location", 0)
        badges = QLabel(
            f"🧭  {pos%16+1}, {pos//16+1}     ✧  {view.get('provisional_score',0)} relics"
            f"     📖  {journal.get('explored',0)} rooms explored"
            f"     ✦  {len(view.get('inventory',[]))} sigils")
        badges.setStyleSheet("color:#c3dbc7; font-size:12px;")
        column.addWidget(badges)

        if pending or session.get("pending_action") or view.get("checkin_feedback"):
            state = (f"✧  {pending} discoveries in your satchel · "
                     + ("⏳ Sharing is in progress" if session.get("pending_action")
                        else "Saved locally · three discoveries share automatically, or make camp"
                        if pending else str(view.get("checkin_feedback") or "Shared progress confirmed")))
            badge = QLabel(state)
            badge.setWordWrap(True)
            badge.setStyleSheet("font-size:12px; color:#f8d796;")
            column.addWidget(badge)

        row = QHBoxLayout()
        row.setSpacing(14)
        # The small compass and contextual verbs are the entire primary
        # control surface, rather than 15 competing command buttons.
        compass = QGridLayout()
        compass.setSpacing(6)
        for label, direction, r, c in (
            ("↑", "north", 0, 1), ("←", "west", 1, 0),
            ("↓", "south", 2, 1), ("→", "east", 1, 2)
        ):
            button = QPushButton(label)
            button.setFixedSize(58, 47)
            button.setToolTip(f"Travel {direction} · local, no RF")
            px, py = pos % 16, pos // 16
            blocked = ((direction == "north" and py == 0)
                       or (direction == "south" and py == 15)
                       or (direction == "west" and px == 0)
                       or (direction == "east" and px == 15))
            button.setEnabled(local_ok and not blocked)
            button.clicked.connect(lambda checked=False, cmd=direction:
                                   self._run(partial(self.engine.play_wayfarer, sid, cmd)))
            compass.addWidget(button, r, c)
        row.addLayout(compass)
        verbs = QVBoxLayout()
        verbs.setSpacing(6)
        def add_verb(command, label):
            try:
                preview = self.engine.preview_wayfarer(sid, command)
                name = label + ("  📡" if preview.get("will_transmit") else "")
            except ValueError:
                name = label
            button = QPushButton(name)
            button.setEnabled(local_ok)
            button.clicked.connect(lambda checked=False, cmd=command:
                                   self._run(partial(self.engine.play_wayfarer, sid, cmd)))
            verbs.addWidget(button)
        add_verb("search", "🔎  Search this room")
        if view.get("object") == "sigil":
            add_verb("take sigil", "✦  Claim the sigil")
        if view.get("object") == "vault":
            pick = QComboBox()
            for name in ("north", "east", "south", "west"):
                pick.addItem("↗  " + name.title(), name)
            pick.setToolTip("Choose your answer to the vault inscription")
            pick.setEnabled(local_ok)
            verbs.addWidget(pick)
            solve = QPushButton("🗝  Solve the vault")
            solve.setEnabled(local_ok and bool(view.get("inventory")))
            def label_solve():
                try:
                    on_air = self.engine.preview_wayfarer(
                        sid, "answer " + pick.currentData()).get("will_transmit")
                except ValueError:
                    on_air = False
                solve.setText("🗝  Solve the vault" + ("  📡" if on_air else ""))
            pick.currentIndexChanged.connect(lambda _: label_solve())
            label_solve()
            solve.clicked.connect(lambda: self._run(partial(
                self.engine.play_wayfarer, sid, "answer " + pick.currentData())))
            verbs.addWidget(solve)
        if pending and tx_ok:
            camp_preview = self.engine.preview_wayfarer(sid, "camp")
            if camp_preview.get("will_transmit"):
                camp = QPushButton("⛺  Make camp  📡")
                camp.setToolTip("Share the discoveries in your satchel as one RF batch")
                camp.setEnabled(local_ok)
                camp.clicked.connect(lambda: self._run(
                    partial(self.engine.play_wayfarer, sid, "camp")))
                verbs.addWidget(camp)
        row.addLayout(verbs, 1)

        command_drafts = getattr(self, "_wayfarer_command_drafts", None)
        if command_drafts is None:
            command_drafts = {}
            self._wayfarer_command_drafts = command_drafts
        command = QLineEdit()
        command.setPlaceholderText("Type an expedition: east 3, search, south 2, take sigil, camp …")
        command.setText(command_drafts.get(sid, ""))
        command.setEnabled(local_ok)
        run = QPushButton("▶  Set out")
        run.setObjectName("wayfarerHero")
        run.setEnabled(False)
        result = QLabel("Plan several steps. Discoveries queue silently until the third one or camp.")
        result.setWordWrap(True)
        result.setStyleSheet("color:#bccfbd; font-size:12px;")
        def preview_route(text):
            try:
                command_text = (text or "").strip()
                is_camp = command_text.casefold() == "camp"
                is_reading = command_text.casefold() in (
                    "look","l","read","journal","map","inventory","i","inspect","examine")
                actions = b"" if is_camp else parse_expedition(command_text or "look",limit=64)
                preview = self.engine.preview_wayfarer(sid, command_text or "look")
                rf = bool(preview.get("will_transmit"))
                run.setText("▶  Set out  📡" if rf else "▶  Set out")
                run.setEnabled(local_ok and bool(command_text) and
                               (is_camp or is_reading or bool(actions)))
                summary = preview["description"]
                if preview.get("new_events"):
                    summary += f"  · ✧ {preview['new_events']} new discovery(s)"
                result.setText(summary + (" · 📡 Shared changes will be bundled"
                                         if rf else " · Local exploration"))
            except (ValueError, KeyError) as exc:
                run.setEnabled(False)
                result.setText(str(exc))
        command.textChanged.connect(preview_route)
        command.textChanged.connect(lambda text: command_drafts.__setitem__(sid, text))
        def travel():
            if run.isEnabled() and command.text().strip():
                text = command.text()
                command_drafts.pop(sid, None)
                self._run(partial(self.engine.play_wayfarer, sid, text))
        run.clicked.connect(travel)
        command.returnPressed.connect(travel)
        controls = QHBoxLayout()
        controls.addWidget(command, 4)
        controls.addWidget(run, 1)
        column.addLayout(controls)
        column.addWidget(result)

        # Typing is the default. Keep the optional quick controls collapsed
        # while retaining the operator's choice across game refreshes.
        expanded_by_session = getattr(self, "_wayfarer_controls_open", None)
        if expanded_by_session is None:
            expanded_by_session = {}
            self._wayfarer_controls_open = expanded_by_session
        quick_panel = QWidget()
        quick_panel.setLayout(row)
        expanded = bool(expanded_by_session.get(sid, False))
        quick_panel.setVisible(expanded)
        toggle = QPushButton("▾ Hide compass & actions" if expanded
                             else "▸ Show compass & actions (optional)")
        toggle.setObjectName("wayfarerToggleControls")
        toggle.setCheckable(True)
        toggle.setChecked(expanded)
        def toggle_controls(opened):
            expanded_by_session[sid] = opened
            quick_panel.setVisible(opened)
            toggle.setText("▾ Hide compass & actions" if opened
                           else "▸ Show compass & actions (optional)")
        toggle.toggled.connect(toggle_controls)
        column.addWidget(toggle)
        column.addWidget(quick_panel)

        footer = QLabel("📡  Only the action that sends the batch gets this icon. "
                        "Searching and collecting can quietly queue discoveries; travel never transmits.")
        footer.setWordWrap(True)
        footer.setStyleSheet("color:#a7beae; font-size:11px;")
        column.addWidget(footer)
        preview_route(command.text())
        # Let the adventure fill the available game area instead of
        # collapsing into a narrow, awkward column around its buttons.
        self.board_layout.setAlignment(Qt.AlignmentFlag(0))
        self.board_layout.addWidget(widget)

    def _render_uno(self, session: dict, view: dict):
        """UNO card-table UX; only the local seat is rendered face-up."""
        from PySide6.QtWidgets import QFrame
        data=view["uno"]
        mine=self.settings.callsign
        own=next((h for h in data["hands"] if h["player"]==mine),None)
        enabled=(own is not None and not self.settings.observer_mode
                 and session["status"]=="active" and not session["pending_action"]
                 and not session.get("resync_pending") and
                 session["current_player"]==mine and
                 (self.settings.transport=="practice" or self.settings.tx_enabled))
        colors={"red":("#d83f51","#fff9ee"),"yellow":("#f0cc45","#1b3041"),
                "green":("#23906c","#fff9ee"),"blue":("#2b6ecc","#fff9ee"),
                "wild":("#393c78","#fff9ee")}
        root=QFrame()
        root.setObjectName("unoTable")
        root.setStyleSheet("""
            QFrame#unoTable {background:qradialgradient(cx:.5,cy:.3,radius:.8,
                stop:0 #2e1b4e,stop:1 #100c21);border:2px solid #683d93;border-radius:22px;}
            QLabel {color:#e8f4ff;background:transparent;}
            QLabel#unoTitle {font-size:24px;font-weight:900;color:#ffe182;}
            QLabel#unoInfo {color:#ccdaed;font-size:12px;}
            QPushButton#unoCard {border:3px solid #fff9e6;border-radius:12px;
                min-width:58px;min-height:82px;font-size:20px;font-weight:900;}
            QPushButton#unoCard:disabled {border-color:#527191;}
            QLabel#unoBack {background:#3e255f;border:1px solid #d45bbb;border-radius:5px;
                color:#ffe2a4;font-size:15px;min-width:22px;min-height:29px;}
            QPushButton#unoPick {border:2px solid #fff5d2;border-radius:8px;padding:10px;font-weight:900;}
            QPushButton#unoDraw {background:#e9bd5d;color:#253244;
                padding:12px;border:1px solid #ffe59d;border-radius:9px;font-weight:900;}
        """)
        layout=QVBoxLayout(root);layout.setContentsMargins(16,16,16,16);layout.setSpacing(10)
        title=QLabel("UNO!  ·  COLOR CLASH");title.setObjectName("unoTitle")
        title.setAlignment(Qt.AlignmentFlag.AlignCenter);layout.addWidget(title)
        subtitle=QLabel("MATCH THE COLOR OR FACE  ·  WILDS PICK A NEW COLOR")
        subtitle.setObjectName("unoInfo");subtitle.setAlignment(Qt.AlignmentFlag.AlignCenter);layout.addWidget(subtitle)
        header=QHBoxLayout();header.setAlignment(Qt.AlignmentFlag.AlignCenter)
        deck=QLabel(f"◆  DECK\n{data['deck_count']} cards")
        deck.setAlignment(Qt.AlignmentFlag.AlignCenter);header.addWidget(deck)
        top=data["top"]
        discard=QLabel(top["face"])
        discard.setObjectName("unoUpcard")
        discard.setAlignment(Qt.AlignmentFlag.AlignCenter)
        bg,fg=colors[top["color"]]
        discard.setStyleSheet(f"background:{bg};color:{fg};border:5px solid #fff9e3;"
                              "border-radius:14px;font-size:28px;font-weight:900;"
                              "min-width:78px;min-height:112px;")
        header.addWidget(discard)
        color_label=QLabel("ACTIVE COLOR\n"+data["color"].upper())
        color_label.setAlignment(Qt.AlignmentFlag.AlignCenter)
        active_bg,active_fg=colors[data["color"]]
        color_label.setStyleSheet(f"background:{active_bg};color:{active_fg};border-radius:9px;"
                                  "padding:12px;font-weight:800;")
        header.addWidget(color_label);layout.addLayout(header)
        status=QLabel(("GAME OVER" if data["phase"]=="winner" else
                       "YOUR TURN" if session["current_player"]==mine else
                       f"WAITING FOR {session['current_player']}")
                      +("  ·  ↻ CLOCKWISE" if data["direction"]==1 else "  ·  ↺ REVERSED"))
        status.setStyleSheet("color:#ffe182;font-weight:800;");status.setAlignment(Qt.AlignmentFlag.AlignCenter)
        layout.addWidget(status)
        for seat in data["hands"]:
            if seat["player"]==mine:continue
            opponent=QFrame();opponent.setStyleSheet(
                "background:#112b44;border:1px solid #406994;border-radius:10px;")
            row=QVBoxLayout(opponent);row.setContentsMargins(8,6,8,6);row.setSpacing(4)
            name=QLabel(f"{seat['player']}  ·  {seat['count']} cards"
                        +("  ·  UNO!" if seat["uno"] else ""))
            name.setAlignment(Qt.AlignmentFlag.AlignCenter);row.addWidget(name)
            backs=QHBoxLayout();backs.setAlignment(Qt.AlignmentFlag.AlignCenter)
            for _ in range(min(seat["count"],12)):
                back=QLabel("✦");back.setObjectName("unoBack")
                back.setAlignment(Qt.AlignmentFlag.AlignCenter);backs.addWidget(back)
            if seat["count"]>12:
                backs.addWidget(QLabel(f"+{seat['count']-12}"))
            row.addLayout(backs);layout.addWidget(opponent)
        if own:
            own_title=QLabel("YOUR HAND"+("  ·  UNO!" if own["uno"] else
                                           f"  ·  {own['count']} CARDS"))
            own_title.setStyleSheet("color:#ffe182;font-size:15px;font-weight:900;")
            own_title.setAlignment(Qt.AlignmentFlag.AlignCenter);layout.addWidget(own_title)
            grid=QGridLayout();grid.setSpacing(7)
            for index,card in enumerate(own["cards"]):
                button=QPushButton(card["face"]);button.setObjectName("unoCard")
                bg,fg=colors[card["color"]]
                button.setStyleSheet(f"background:{bg};color:{fg};"
                                     "border:3px solid #fff9e3;border-radius:11px;"
                                     "min-height:78px;min-width:57px;font-size:19px;font-weight:900;"
                                     +("opacity:.5;" if not card["playable"] else ""))
                button.setToolTip(card["label"]+
                                  (" · playable" if card["playable"] else " · not playable"))
                button.setEnabled(enabled and card["playable"])
                if card["color"]=="wild":
                    def pick_wild(checked=False,card_id=card["card_id"]):
                        dialog=QDialog(self);dialog.setWindowTitle("Wild card · choose a color")
                        box=QVBoxLayout(dialog);box.addWidget(QLabel("Choose your next color"))
                        picks=QGridLayout()
                        for i,color in enumerate(data["colors"]):
                            choose=QPushButton(color.title());choose.setObjectName("unoPick")
                            bg,fg=colors[color]
                            choose.setStyleSheet(f"background:{bg};color:{fg};border-radius:8px;padding:12px;")
                            choose.clicked.connect(lambda checked=False,c=card_id,j=i:
                                                   (dialog.accept(),self._submit_action(bytes([c,j]))))
                            picks.addWidget(choose,i//2,i%2)
                        box.addLayout(picks);dialog.exec()
                    button.clicked.connect(pick_wild)
                else:
                    button.clicked.connect(lambda checked=False,c=card["card_id"]:
                                           self._submit_action(bytes([c])))
                grid.addWidget(button,index//7,index%7)
            layout.addLayout(grid)
            draw=QPushButton("⬇  DRAW & PASS  📡");draw.setObjectName("unoDraw")
            draw.setEnabled(enabled)
            draw.clicked.connect(lambda:self._submit_action(bytes([255])))
            layout.addWidget(draw)
        else:
            watch=QLabel("WATCHING · ALL HANDS FACE-DOWN")
            watch.setAlignment(Qt.AlignmentFlag.AlignCenter);layout.addWidget(watch)
        if data["phase"]=="winner":
            champion=QLabel("🏆  "+str(view.get("winner"))+" WINS UNO!")
            champion.setStyleSheet("color:#ffe182;font-size:22px;font-weight:900;")
            champion.setAlignment(Qt.AlignmentFlag.AlignCenter);layout.addWidget(champion)
        self.board_layout.addWidget(root)

    def _render_poker(self, session: dict, view: dict):
        """Playful five-card-draw table; only this station's hand is face-up."""
        from PySide6.QtWidgets import QFrame
        sid=session["id"]
        poker=view["poker"]
        mine=self.settings.callsign
        own=next((hand for hand in poker["hands"] if hand["player"]==mine),None)
        enabled=(own is not None and not self.settings.observer_mode
                 and session["status"]=="active" and not session["pending_action"]
                 and not session.get("resync_pending")
                 and session["current_player"]==mine
                 and (self.settings.transport=="practice" or self.settings.tx_enabled))
        selected=self._poker_discards.setdefault(sid,set())
        selected.intersection_update(range(5))
        if len(selected)>3:
            selected.clear()

        table=QFrame()
        table.setObjectName("pokerTable")
        table.setStyleSheet("""
            QFrame#pokerTable { background:qradialgradient(cx:.5,cy:.45,radius:.8,
              stop:0 #30204d,stop:1 #130e24); border:2px solid #9266bd;
              border-radius:28px; }
            QLabel { color:#f8f2df; background:transparent; }
            QLabel#pokerEyebrow { color:#f7d58a; font-size:11px; font-weight:800;
              letter-spacing:2px; }
            QLabel#pokerMuted { color:#c6ddce; font-size:11px; }
            QPushButton#pokerCard { background:#fffaf0; color:#18212b;
              border:2px solid #d8cdb6; border-radius:9px;
              font-size:23px; font-weight:900; min-width:58px; max-width:58px;
              min-height:82px; max-height:82px; }
            QPushButton#pokerCard[red="true"] { color:#c73548; }
            QPushButton#pokerCard:checked { border:3px solid #ffcf64;
              background:#fff0c8; margin-top:-5px; }
            QPushButton#pokerCard:disabled { opacity:.9; }
            QLabel#pokerBack { background:qlineargradient(x1:0,y1:0,x2:1,y2:1,
              stop:0 #253d70,stop:1 #101b39); color:#f2d18b;
              border:2px solid #e3c27e; border-radius:8px;
              min-width:36px; max-width:36px; min-height:54px; max-height:54px;
              font-size:24px; font-weight:900; }
            QPushButton#pokerPrimary { background:#f5ca68; color:#1d342b;
              border:1px solid #ffe3a1; border-radius:9px; padding:9px 18px;
              font-weight:900; }
            QPushButton#pokerSecondary { background:#133f36; color:#f4ead0;
              border:1px solid #82ad92; border-radius:9px; padding:9px 18px;
              font-weight:800; }
        """)
        box=QVBoxLayout(table);box.setContentsMargins(20,18,20,18);box.setSpacing(12)
        eyebrow=QLabel("♠  THE CARD ROOM  ♥");eyebrow.setObjectName("pokerEyebrow")
        eyebrow.setAlignment(Qt.AlignmentFlag.AlignCenter);box.addWidget(eyebrow)
        title=QLabel({"holdem":"TEXAS HOLD'EM","omaha":"OMAHA","draw":"FIVE-CARD DRAW"}.get(
            poker.get("variant","draw")))
        title.setStyleSheet("font-size:23px;font-weight:900;color:#fff7e5;")
        title.setAlignment(Qt.AlignmentFlag.AlignCenter);box.addWidget(title)
        status=("SHOWDOWN" if poker["phase"]=="showdown" else
                f"{session['current_player']} IS DRAWING" if session["current_player"] else "ROUND COMPLETE")
        meta=QLabel(f"{status}     ·     {poker['deck_count']} IN THE DECK")
        meta.setObjectName("pokerMuted");meta.setAlignment(Qt.AlignmentFlag.AlignCenter);box.addWidget(meta)

        if "hand" in poker:
            meta.setText(poker.get("phase_label",poker["phase"].upper())+" · "+poker["match_status"])
            chips=QLabel(poker["stack_status"]);chips.setAlignment(Qt.AlignmentFlag.AlignCenter)
            chips.setStyleSheet("color:#ffe08a;font-weight:800;");box.addWidget(chips)
            if poker["hand_result"]:
                result=QLabel(poker["hand_result"]);result.setAlignment(Qt.AlignmentFlag.AlignCenter);box.addWidget(result)
        if poker.get("controls"):
            bar=QGridLayout()
            if "hand" not in poker:
                box.addWidget(QLabel("Tournament · 100 play chips each · choose a match length, or play a quick hand"))
            for index,choice in enumerate(poker["controls"]):
                button=QPushButton(choice["label"]);button.setObjectName("pokerSecondary")
                button.setEnabled(enabled)
                button.clicked.connect(lambda checked=False, action=bytes(choice["action"]):self._submit_action(action))
                bar.addWidget(button,index//3,index%3)
            box.addLayout(bar)
        seats=QHBoxLayout();seats.setSpacing(14)
        for i,hand in enumerate(poker["hands"]):
            if hand["player"]==mine:
                continue
            seat=QFrame();seat.setStyleSheet("background:rgba(2,28,24,.38);border:1px solid rgba(244,224,178,.3);border-radius:12px;")
            seat_box=QVBoxLayout(seat);seat_box.setContentsMargins(10,8,10,8);seat_box.setSpacing(5)
            name=QLabel("♟  "+hand["player"]);name.setStyleSheet("font-weight:800;color:#fff3d4;")
            seat_box.addWidget(name)
            backs=QHBoxLayout();backs.setSpacing(3)
            for _ in range(hand["count"]):
                back=QLabel("✦");back.setObjectName("pokerBack");back.setAlignment(Qt.AlignmentFlag.AlignCenter);backs.addWidget(back)
            seat_box.addLayout(backs)
            seat_box.addWidget(QLabel("Cards hidden · "+("Done" if i<poker["turn_index"] or poker["phase"]=="showdown" else "Waiting")))
            seats.addWidget(seat)
        if seats.count():
            box.addLayout(seats)
        if poker.get("variant"):
            board_title=QLabel(("OMAHA · USE TWO HOLE CARDS" if poker["variant"]=="omaha" else "TEXAS HOLD'EM · BEST FIVE")
                               +"  ·  "+poker["street"].upper())
            board_title.setStyleSheet("color:#ffe4a5;font-size:12px;font-weight:800;")
            board_title.setAlignment(Qt.AlignmentFlag.AlignCenter);box.addWidget(board_title)
            cards_row=QHBoxLayout();cards_row.setAlignment(Qt.AlignmentFlag.AlignCenter);cards_row.setSpacing(7)
            for position in range(5):
                card=poker["board"][position] if position<len(poker["board"]) else None
                label=QLabel(card["value"]+card["suit"] if card else "◆")
                label.setObjectName("pokerCommunityCard")
                label.setAlignment(Qt.AlignmentFlag.AlignCenter)
                label.setStyleSheet("background:#fffaf0;color:"+
                    ("#c73548" if card and card["color"]=="red" else "#172e32" if card else "#344f71")+
                    ";border:2px solid #d8cdb6;border-radius:7px;"
                    "font-size:20px;font-weight:900;min-width:46px;min-height:65px;")
                cards_row.addWidget(label)
            box.addLayout(cards_row)
        if own:
            own_label=QLabel("YOUR HAND  ·  "+own["hand_name"].upper()+"  ·  TAP UP TO THREE TO DISCARD")
            own_label.setStyleSheet("color:#ffe3a1;font-size:12px;font-weight:900;letter-spacing:1px;")
            own_label.setAlignment(Qt.AlignmentFlag.AlignCenter);box.addWidget(own_label)
            cards=QHBoxLayout();cards.setSpacing(8);cards.setAlignment(Qt.AlignmentFlag.AlignCenter)
            card_buttons=[]
            for i,card in enumerate(own["cards"]):
                button=QPushButton(f"{card['value']}\n{card['suit']}")
                button.setObjectName("pokerCard");button.setProperty("red",card["color"]=="red")
                button.setCheckable(True);button.setChecked(i in selected)
                button.setEnabled(enabled and poker["phase"]=="draw")
                button.setToolTip(f"{card['value']}{card['suit']} · "+("Discard" if i in selected else "Keep"))
                cards.addWidget(button);card_buttons.append(button)
            def update_selection(index,checked):
                if checked and len(selected)>=3:
                    card_buttons[index].blockSignals(True);card_buttons[index].setChecked(False);card_buttons[index].blockSignals(False)
                    return
                if checked:selected.add(index)
                else:selected.discard(index)
                count=len(selected)
                draw_button.setText(f"Draw {count} card"+("s" if count!=1 else "")+"  ↗")
                draw_button.setEnabled(enabled and count>0 and poker["phase"]=="draw")
                instruction.setText(f"{count} selected · Keep the cards you like. Three discards maximum.")
                for j,card_button in enumerate(card_buttons):
                    card_button.setToolTip(f"{own['cards'][j]['value']}{own['cards'][j]['suit']} · "+("Discard" if j in selected else "Keep"))
            for i,button in enumerate(card_buttons):
                button.toggled.connect(partial(update_selection,i))
            box.addLayout(cards)
            instruction=QLabel(f"{len(selected)} selected · Keep the cards you like. Three discards maximum.")
            instruction.setObjectName("pokerMuted");instruction.setAlignment(Qt.AlignmentFlag.AlignCenter);box.addWidget(instruction)
            actions=QHBoxLayout();actions.setAlignment(Qt.AlignmentFlag.AlignCenter);actions.setSpacing(10)
            draw_button=QPushButton(f"Draw {len(selected)} card"+("s" if len(selected)!=1 else "")+"  ↗")
            draw_button.setObjectName("pokerPrimary")
            draw_button.setEnabled(enabled and bool(selected) and poker["phase"]=="draw")
            def submit_draw():
                mask=sum(1<<i for i in selected)
                self._poker_discards.pop(sid,None)
                self._submit_action(bytes([mask]))
            draw_button.clicked.connect(submit_draw)
            stand=QPushButton("Stand pat  ✓");stand.setObjectName("pokerSecondary")
            stand.setEnabled(enabled and poker["phase"]=="draw")
            def stand_pat():
                self._poker_discards.pop(sid,None)
                self._submit_action(bytes([0]))
            stand.clicked.connect(stand_pat)
            actions.addWidget(draw_button);actions.addWidget(stand)
            if poker["phase"]=="draw":box.addLayout(actions)
            else:
                draw_button.hide();stand.hide();instruction.hide()
                own_label.setText("YOUR HAND · "+own["hand_name"].upper())
        else:
            note=QLabel("Your seat is not in this hand. All cards remain face-down.")
            note.setAlignment(Qt.AlignmentFlag.AlignCenter);box.addWidget(note)
        if poker["phase"]=="showdown":
            result=QLabel(("🏆  "+str(view.get("winner"))+(" WINS THE MATCH!" if "hand" in poker else " WINS!") if view.get("winner") else "🤝  IT'S A TIE"))
            result.setStyleSheet("font-size:20px;font-weight:900;color:#ffe08a;")
            result.setAlignment(Qt.AlignmentFlag.AlignCenter);box.addWidget(result)
            if own:
                box.addWidget(QLabel("Your hand: "+self.engine.registry.by_id(16).hand_name(
                    [card["card_id"] for card in own["cards"]])))
        elif "hand" not in poker:
            footer=QLabel("Quick hand · or choose a tournament above")
            footer.setObjectName("pokerMuted");footer.setAlignment(Qt.AlignmentFlag.AlignCenter);box.addWidget(footer)
        self.board_layout.addWidget(table)

    def _render_dots(self, session: dict, view: dict):
        """Purpose-built dots and lines; never draw a button for empty boxes."""
        host=QWidget()
        host.setObjectName("dotsBoardHost")
        layout=QVBoxLayout(host)
        layout.setContentsMargins(6,12,6,12)
        layout.setSpacing(12)
        board=QWidget()
        board.setObjectName("dotsBoard")
        grid=QGridLayout(board)
        grid.setContentsMargins(0,0,0,0)
        grid.setSpacing(0)
        colors=("#75678e","#00f5ff","#ffcb67","#eca2ff","#71b9ff")
        # Allow a full 4x4 board in the compact desktop viewport too.
        dot_size=24
        available_width=max(195,self.board_scroll.viewport().width()-36)
        edge_size=max(33,min(66,int((available_width-4*dot_size)/3)))
        allowed=(not self.settings.observer_mode and session["status"]=="active"
                 and not session.get("pending_action") and not session.get("resync_pending")
                 and (self.settings.transport=="practice" or
                      (self.settings.tx_enabled and session["current_player"]==self.settings.callsign)))
        for cell in view.get("cells",[]):
            r,c=cell["row"],cell["col"]
            if r%2==0 and c%2==0:
                point=QLabel("●")
                point.setObjectName("dotsPoint")
                point.setAlignment(Qt.AlignmentFlag.AlignCenter)
                point.setFixedSize(24,24)
                point.setStyleSheet("color:#e0e9f3;background:transparent;border:0;font-size:13px")
                grid.addWidget(point,r,c)
            elif (r+c)%2==1:
                horizontal=r%2==0
                edge=(r//2*3+c//2) if horizontal else (12+r//2*4+c//2)
                owner=int(cell.get("owner") or 0)
                line=QPushButton(("━━━━" if edge_size>=50 else "━━") if horizontal else "┃")
                line.setObjectName("dotsEdge")
                line.setProperty("edgeId",edge)
                line.setProperty("edgeOwner",owner)
                line.setFixedSize(edge_size,dot_size) if horizontal else line.setFixedSize(dot_size,edge_size)
                line.setEnabled(bool(allowed and cell.get("action") is not None))
                line.setFocusPolicy(Qt.FocusPolicy.StrongFocus)
                line.setAccessibleName(("Horizontal" if horizontal else "Vertical")+
                                       f" edge {edge+1}, "+("available" if not owner else "drawn"))
                line.setStyleSheet(f"""QPushButton{{background:transparent;border:none;
                    color:{colors[owner]};font-size:{15 if horizontal else 28}px;padding:0}}
                    QPushButton:disabled{{color:{colors[owner]}}}
                    QPushButton:enabled:hover,QPushButton:enabled:focus{{color:#def8ef}}""")
                if cell.get("action") is not None:
                    line.clicked.connect(lambda checked=False,a=bytes(cell["action"]):self._submit_action(a))
                grid.addWidget(line,r,c)
        layout.addWidget(board,0,Qt.AlignmentFlag.AlignHCenter)
        hint=QLabel("Select a gray line. Close a square to score and take another turn."
                    if allowed else "Gray lines are free; colored lines have been claimed.")
        hint.setObjectName("dotsHelp")
        hint.setWordWrap(True)
        hint.setAlignment(Qt.AlignmentFlag.AlignCenter)
        hint.setStyleSheet("color:#afc4d0;font-size:12px")
        layout.addWidget(hint)
        self.board_layout.addWidget(host)

    def _render_state(self, session: dict):
        view = session["view"]
        self.board_layout.setAlignment(Qt.AlignmentFlag(0) if view["kind"] in ("scorched-earth", "world-conquest") else Qt.AlignmentFlag.AlignCenter)
        if view["kind"] == "scorched-earth":
            self._render_scorched(session, view)
        elif view["kind"] == "world-conquest":
            self._render_world_conquest(session, view)
        elif view["kind"] == "table-game" and session["game_id"] == 18 and view.get("version") == 3:
            self._render_wayfarer_adventure(session, view)
        elif view["kind"] == "table-game" and session["game_id"] == 14:
            self._render_dots(session,view)
        elif view["kind"] == "table-game" and session["game_id"] == 15:
            self._render_uno(session, view)
        elif view["kind"] == "table-game" and session["game_id"] == 16:
            self._render_poker(session, view)
        elif view["kind"] == "table-game":
            host = QWidget(); box = QVBoxLayout(host)
            enabled = (not self.settings.observer_mode and session["status"] == "active"
                       and not session["pending_action"] and not session.get("resync_pending")
                       and (self.settings.transport == "practice" or
                            (self.settings.tx_enabled and session["current_player"] == self.settings.callsign)))
            for line in view["lines"]:
                label = QLabel(line); label.setTextFormat(Qt.TextFormat.PlainText)
                label.setWordWrap(True); box.addWidget(label)
            panel = QWidget(); grid = QGridLayout(panel); grid.setSpacing(3)
            palette = ("#73869c", "#00cfa4", "#ffad56", "#a891ff", "#55adff")
            for cell in view.get("cells", []):
                action = cell.get("action")
                button = QPushButton(cell["label"]); button.setFixedSize(42, 42)
                button.setEnabled(enabled and action is not None)
                button.setStyleSheet("font-size:20px;color:%s;" % palette[cell.get("owner", 0)])
                if action is not None:
                    button.clicked.connect(lambda checked=False, a=bytes(action): self._submit_action(a))
                grid.addWidget(button, cell["row"], cell["col"])
            for i, choice in enumerate(view["choices"]):
                button = QPushButton(choice["label"]); button.setEnabled(enabled)
                button.clicked.connect(lambda checked=False, a=bytes(choice["action"]): self._submit_action(a))
                grid.addWidget(button, i // 3, i % 3)
            if session["game_id"] == 18:
                from .games.wayfarer import parse_expedition
                command = QLineEdit()
                command.setPlaceholderText("east 2, search, take sigil, answer west — local v3 up to 64")
                hint = QLabel("Compose an expedition locally; only Send transmits it.")
                hint.setWordWrap(True)
                is_local = view.get("version") == 3
                local_ok = (not self.settings.observer_mode and session["status"] == "active"
                            and session["current_player"] == self.settings.callsign)
                send = QPushButton("Explore locally · no RF" if is_local else "Transmit expedition")
                send.setEnabled(local_ok if is_local else enabled)
                command.setEnabled(local_ok if is_local else enabled)
                def preview_wayfarer(text):
                    try:
                        action = parse_expedition(text or "look",limit=64 if is_local else 8)
                        result = self.engine.preview_wayfarer(session["id"], text or "look")
                        details = result["description"]
                        if result["events"]: details += " " + " ".join(result["events"])
                        journal = result["journal"]
                        hint.setText(details + f"  · {journal['explored']} rooms in local journal"
                                     + (" · no RF until Check in" if is_local else f" · {len(action)} RF action bytes on Send"))
                        send.setEnabled((local_ok if is_local else enabled) and bool(action))
                    except (ValueError, KeyError) as exc:
                        hint.setText(str(exc))
                        send.setEnabled(False)
                def send_wayfarer():
                    try:
                        action = parse_expedition(command.text(),limit=64 if is_local else 8)
                        if action and is_local and local_ok:
                            self._run(partial(self.engine.explore_wayfarer, session["id"], command.text()))
                        elif action and enabled:
                            self._submit_action(action)
                    except ValueError as exc:
                        hint.setText(str(exc))
                command.textChanged.connect(preview_wayfarer)
                command.returnPressed.connect(send_wayfarer)
                send.clicked.connect(send_wayfarer)
                box.addWidget(command)
                box.addWidget(hint)
                box.addWidget(send)
                if is_local:
                    pending = view.get("pending_count", 0)
                    status_text = QLabel(f"{pending} provisional shared changes · {view.get('checkin_feedback', '')}")
                    status_text.setWordWrap(True)
                    checkin = QPushButton("Check in shared changes · RF")
                    checkin.setEnabled(local_ok and pending > 0 and not session.get("pending_action")
                                      and (self.settings.transport == "practice" or self.settings.tx_enabled))
                    checkin.clicked.connect(lambda: self._run(partial(self.engine.checkin_wayfarer, session["id"])))
                    box.addWidget(status_text)
                    box.addWidget(checkin)
                preview_wayfarer("")
            box.addWidget(panel); self.board_layout.addWidget(host)
        elif view["kind"] == "grid":
            board = QWidget(); grid = QGridLayout(board); grid.setSpacing(12)
            grid.setContentsMargins(18, 18, 18, 18)
            board.setStyleSheet("""
                QWidget {
                    background: qlineargradient(x1:0, y1:0, x2:0, y2:1, stop:0 #121c2c, stop:1 #0a111b);
                    border: 1px solid rgba(100, 160, 240, 0.16);
                    border-radius: 20px;
                }
            """)
            my_turn = not self.settings.observer_mode and (self.settings.transport == "practice" or session["current_player"] == self.settings.callsign) and session["status"] == "active" and not session["pending_action"] and not session.get("resync_pending") and (self.settings.transport == "practice" or self.settings.tx_enabled)
            for cell, value in enumerate(view["cells"]):
                val = value.strip()
                text = "✕" if val == "X" else "○" if val == "O" else str(cell + 1)
                button = QPushButton(text); button.setObjectName(f"boardCell{cell}")
                button.setFixedSize(116, 110); button.setEnabled(my_turn and not val)
                if self.settings.color_scheme == "monochrome":
                    btn_style = "font-size:36px;font-weight:800;color:#ffffff;background:#222;border:2px solid #555;border-radius:14px;"
                elif val == "X":
                    btn_style = ("QPushButton { font-size:54px;font-weight:900;color:#00f5c4;"
                                 "background:qlineargradient(x1:0,y1:0,x2:0,y2:1,stop:0 #122838,stop:1 #081724);"
                                 "border:2px solid #00f5c4;border-radius:16px; }")
                elif val == "O":
                    btn_style = ("QPushButton { font-size:54px;font-weight:900;color:#ff9f43;"
                                 "background:qlineargradient(x1:0,y1:0,x2:0,y2:1,stop:0 #2a1f14,stop:1 #160f08);"
                                 "border:2px solid #ff9f43;border-radius:16px; }")
                else:
                    btn_style = ("""
                        QPushButton {
                            font-size: 20px; font-weight: 700; color: #5a7495;
                            background: qlineargradient(x1:0, y1:0, x2:0, y2:1, stop:0 #152236, stop:1 #0c1522);
                            border: 1px solid rgba(100, 160, 240, 0.22); border-radius: 16px;
                        }
                        QPushButton:hover {
                            background: qlineargradient(x1:0, y1:0, x2:0, y2:1, stop:0 #1e334e, stop:1 #122236);
                            border: 2px solid #00f5c4; color: #00f5c4;
                        }
                    """)
                button.setStyleSheet(btn_style)
                button.clicked.connect(lambda _checked=False, i=cell: self._submit_action(bytes((i,))))
                grid.addWidget(button, cell // 3, cell % 3)
            self.board_layout.addWidget(board)
        elif view["kind"] == "hexxagon":
            from .games.hexxagon import pack_move
            from PySide6.QtCore import QPoint
            from PySide6.QtGui import QPolygon, QRegion
            host = QWidget(); box = QVBoxLayout(host); box.setSpacing(10)
            hint = QLabel("✦ Select your stone, then a highlighted hex. Solid = clone · dotted = jump.")
            hint.setStyleSheet("background: rgba(0, 245, 196, 0.05); border: 1px solid rgba(0, 245, 196, 0.18); border-radius: 9px; padding: 8px 12px; color: #94a3b8; font-size: 11px;")
            hint.setWordWrap(True); box.addWidget(hint)
            board = QWidget(); board.setFixedSize(350, 310)
            board.setStyleSheet("""
                QWidget {
                    background: qradialgradient(cx:0.5, cy:0.5, radius:0.8, fx:0.5, fy:0.5, stop:0 #101c2e, stop:0.8 #08111b, stop:1 #04080e);
                    border: 1px solid rgba(100, 160, 240, 0.18);
                    border-radius: 18px;
                }
            """)
            enabled = (not self.settings.observer_mode and session["status"] == "active" and not session["pending_action"] and not session.get("resync_pending")
                       and (self.settings.transport == "practice" or (self.settings.tx_enabled and session["current_player"] == self.settings.callsign)))
            buttons, selected = {}, [None]
            legal = set(map(tuple, view["legal_moves"]))
            def paint_selection():
                for cell in view["cells"]:
                    i, owner = cell["id"], cell["owner"]
                    target = (selected[0], i) in legal
                    color = "#00f5c4" if owner == 1 else "#c084fc" if owner == 2 else "#0f1a28"
                    text_color = "#02201d" if owner == 1 else "#1e0838" if owner == 2 else "#475e77"
                    if i == selected[0]:
                        border = "#ffffff"; style = "solid"
                    elif target:
                        is_jump = len(pack_move(selected[0], i)) == 2
                        border = "#fbbf24" if is_jump else "#00f5c4"
                        style = "dotted" if is_jump else "solid"
                    else:
                        border = "#1e324a" if owner == 0 else ("#34d399" if owner == 1 else "#a855f7")
                        style = "solid"
                    buttons[i].setStyleSheet(f"background:{color};color:{text_color};border:2px {style} {border};font-weight:900;font-size:10px;padding:0;")
            def choose(i):
                if (selected[0], i) in legal:
                    self._submit_action(pack_move(selected[0], i)); return
                selected[0] = i if view["cells"][i]["owner"] == view["active_seat"] and selected[0] != i else None
                paint_selection()
            for cell in view["cells"]:
                i, q, r = cell["id"], cell["q"], cell["r"]
                button = QPushButton(str(i + 1), board); button.setObjectName(f"hexCell{i}")
                button.setGeometry(int(156 + 34 * (q + r / 2)), int(136 + 30 * r), 32, 36)
                button.setMask(QRegion(QPolygon([QPoint(16, 0), QPoint(31, 9), QPoint(31, 27), QPoint(16, 35), QPoint(0, 27), QPoint(0, 9)])))
                button.setEnabled(enabled); button.setAccessibleName(f"Hex {i + 1}, " + (session["players"][cell["owner"] - 1] if cell["owner"] else "empty"))
                button.clicked.connect(lambda _checked=False, index=i: choose(index))
                buttons[i] = button
            paint_selection(); box.addWidget(board)
            if not hasattr(self, "_hex_frames"):
                self._hex_frames = {}
            prior = self._hex_frames.get(session["id"])
            self._hex_frames[session["id"]] = (session["revision"], view["cells"])
            if prior and prior[0] + 1 == session["revision"]:
                from .hexxagon_effects import HexLightning
                HexLightning(board, prior[1], view["cells"])
            self.board_layout.addWidget(host)
        elif view["kind"] == "connect-four":
            host = QWidget(); box = QVBoxLayout(host); box.setSpacing(12)
            board = QWidget(); grid = QGridLayout(board); grid.setSpacing(6)
            grid.setContentsMargins(18, 16, 18, 16)
            board.setStyleSheet("""
                QWidget {
                    background: qlineargradient(x1:0, y1:0, x2:0, y2:1, stop:0 #2b1c49, stop:1 #100b20);
                    border: 2px solid #653e91;
                    border-radius: 18px;
                }
            """)
            enabled = not self.settings.observer_mode and (self.settings.transport == "practice" or session["current_player"] == self.settings.callsign) and session["status"] == "active" and not session["pending_action"] and not session.get("resync_pending") and (self.settings.transport == "practice" or self.settings.tx_enabled)
            for col in range(7):
                choose = QPushButton(f"▼ {col+1}"); choose.setFixedSize(54, 42)
                choose.setEnabled(enabled and view["cells"][col] == " ")
                choose.setStyleSheet("""
                    QPushButton {
                        background: qlineargradient(x1:0, y1:0, x2:0, y2:1, stop:0 #272042, stop:1 #18112e);
                        color: #00f5ff;
                        border: 1px solid rgba(0, 245, 196, 0.3);
                        border-radius: 8px;
                        font-weight: 800;
                        font-size: 12px;
                    }
                    QPushButton:hover {
                        background: #00f5ff;
                        color: #02201d;
                        border-color: #00f5ff;
                    }
                    QPushButton:disabled {
                        background: #0d1520;
                        color: #334458;
                        border-color: #162230;
                    }
                """)
                choose.clicked.connect(lambda _checked=False, c=col: self._submit_action(bytes((c,))))
                grid.addWidget(choose, 0, col)
            for row in range(6):
                for col in range(7):
                    mark = view["cells"][row * 7 + col]
                    disc = QLabel()
                    disc.setObjectName(f"connectFourCell{row*7+col}")
                    disc.setAlignment(Qt.AlignmentFlag.AlignCenter)
                    disc.setFixedSize(54, 52)
                    if self.settings.color_scheme == "monochrome":
                        disc_style = f"background:{'#fff' if mark == 'X' else '#555' if mark == 'O' else '#111'};border-radius:26px;border:2px solid #777;"
                    elif mark == "X":
                        disc_style = "background: qradialgradient(cx:0.35, cy:0.35, radius:0.7, fx:0.3, fy:0.3, stop:0 #d9fdff, stop:0.5 #00c0e4, stop:1 #126783); border-radius: 26px; border: 1px solid #62eaff;"
                    elif mark == "O":
                        disc_style = "background: qradialgradient(cx:0.35, cy:0.35, radius:0.7, fx:0.3, fy:0.3, stop:0 #fef08a, stop:0.5 #f59e0b, stop:1 #b45309); border-radius: 26px; border: 1px solid #fbbf24;"
                    else:
                        disc_style = "background: #0d0d18; border: 2px solid #382952; border-radius: 26px;"
                    disc.setStyleSheet(disc_style)
                    grid.addWidget(disc, row + 1, col)
            box.addWidget(board)
            tip = QLabel("Select a column to drop a disc. Four in a row wins.")
            tip.setAlignment(Qt.AlignmentFlag.AlignCenter)
            tip.setObjectName("muted")
            box.addWidget(tip)
            self.board_layout.addWidget(host)
        elif view["kind"] == "battleship":
            from .games.battleship import FLEET
            host = QWidget(); box = QVBoxLayout(host); box.setSpacing(10)
            active = not self.settings.observer_mode and session["status"] == "active" and not session["pending_action"] and not session.get("resync_pending") and (session["current_player"] == self.settings.callsign and (self.settings.transport == "practice" or self.settings.tx_enabled))
            phase_pill = QLabel(f"◈ {session['current_player'] or view.get('winner') or 'GAME OVER'}  ·  {view['phase'].upper() if session['status'] != 'finished' else 'FINISHED'}")
            phase_pill.setStyleSheet("background: rgba(0, 245, 196, 0.08); border: 1px solid rgba(0, 245, 196, 0.25); border-radius: 8px; padding: 6px 12px; color: #00f5c4; font-size: 11px; font-weight: 800; letter-spacing: 1px;")
            box.addWidget(phase_pill)
            if view["phase"] == "setup" and not session.get("private_fleet") and not self.settings.observer_mode and self.settings.callsign in session["players"]:
                self._render_classic_fleet_setup(session, box)
            elif view["phase"] == "setup":
                msg = QLabel("Fleet saved privately · waiting for both stations" if session.get("private_fleet") else "Waiting for both fleets to be deployed")
                msg.setStyleSheet("color: #94a3b8; font-size: 12px; padding: 10px 0;")
                box.addWidget(msg)
            else:
                if session["status"] == "finished":
                    status = f"{view.get('winner') or 'No station'} wins"
                elif view["phase"] == "reply":
                    status = f"Awaiting {session['current_player']}'s report for {chr(65 + view['pending'] % 10)}{view['pending'] // 10 + 1}"
                elif active:
                    status = "Your turn · select an uncalled coordinate"
                else:
                    status = f"Waiting for {session['current_player']} to fire"
                box.addWidget(QLabel(status))
                boards = QBoxLayout(QBoxLayout.Direction.LeftToRight if self.width() >= 1180 else QBoxLayout.Direction.TopToBottom)
                boards.setSpacing(12)
                box.addLayout(boards)
                cell_size = 26 if self.width() >= 1180 else max(18, min(28, (self.width() - 104) // 11))
                def make_board(title, cells, fleet=None, firing=False, revealed=None):
                    panel = QWidget(); panel_layout = QVBoxLayout(panel)
                    panel_layout.setContentsMargins(0, 0, 0, 0)
                    header = QLabel(title)
                    header.setStyleSheet("color: #38bdf8; font-size: 11px; font-weight: 800;")
                    panel_layout.addWidget(header)
                    board = QWidget(); grid = QGridLayout(board)
                    grid.setSpacing(2); grid.setContentsMargins(6, 6, 6, 6)
                    board.setSizePolicy(QSizePolicy.Policy.Fixed, QSizePolicy.Policy.Fixed)
                    _add_radar_coordinates(grid, cell_size)
                    occupied = set(sum(fleet or [], []))
                    sunk_cells = {c for ship in (fleet or []) if all(cells[c] >= 2 for c in ship) for c in ship}
                    for i, value in enumerate(cells):
                        if i in sunk_cells:
                            value = 3
                        text = "○" if value == 1 else "✕" if value == 2 else ("S" if fleet else f"S{value-2}") if value >= 3 else "■" if i in occupied else "□"
                        enabled = firing and active and view["phase"] == "call" and value == 0
                        button = QPushButton(text)
                        button.setObjectName(f"navalEnemy{i}" if firing else f"navalIncoming{i}")
                        _style_naval_button(button, value if value else text, enabled=enabled, cell_size=cell_size)
                        button.setStyleSheet(button.styleSheet().replace("QPushButton {", "QPushButton, QPushButton:disabled {"))
                        button.setEnabled(enabled)
                        button.setToolTip(f"{chr(65+i%10)}{i//10+1}: " + ("sunk" if value >= 3 else "hit" if value == 2 else "miss" if value == 1 else "ship" if i in occupied else "uncalled"))
                        if firing:
                            button.clicked.connect(lambda _=False, cell=i: self._submit_action(bytes((cell,))))
                        grid.addWidget(button, i//10 + 1, i%10 + 1)
                    _draw_naval_fleet(grid, fleet, cell_size, 2, classic=True)
                    if revealed:
                        revealed_fleet = [[] for _ in FLEET]
                        for ship in revealed:
                            revealed_fleet[ship["id"]] = ship["cells"]
                        _draw_naval_fleet(grid, revealed_fleet, cell_size, 2, classic=True)
                        for ship in revealed:
                            for cell in ship["cells"]:
                                _naval_shot_overlay(grid, cell, "S", color="#fbbf24")
                    # Marks above the ship artwork must remain visible, too.
                    for i in occupied:
                        value = 3 if i in sunk_cells else cells[i]
                        if value:
                            _naval_shot_overlay(grid, i, "S" if value >= 3 else "✕" if value == 2 else "○",
                                                color="#fbbf24" if value >= 3 else "#ff6475" if value == 2 else "#ffffff")
                    panel_layout.addWidget(board, 0, Qt.AlignmentFlag.AlignHCenter)
                    if fleet:
                        remaining = sum(not all(cells[c] >= 2 for c in ship) for ship in fleet)
                        summary = QLabel(f"{remaining} / {len(FLEET)} ships afloat")
                        summary.setObjectName("muted"); panel_layout.addWidget(summary)
                        names = QLabel(" · ".join(f"{name}: {'sunk' if all(cells[c] >= 2 for c in ship) else 'afloat'}"
                                                for name, ship in zip(CLASSIC_NAMES, fleet)))
                        names.setWordWrap(True); names.setObjectName("fleetRemaining"); panel_layout.addWidget(names)
                    elif firing:
                        sunk = len({v for v in cells if v >= 3})
                        summary = QLabel(f"{len(FLEET) - sunk} / {len(FLEET)} enemy ships afloat")
                        summary.setObjectName("muted"); panel_layout.addWidget(summary)
                    boards.addWidget(panel)
                if session.get("private_fleet"):
                    make_board("YOUR FLEET · INCOMING FIRE", view["incoming_shots"], session["private_fleet"])
                make_board("ENEMY WATERS · YOUR SHOTS" if view.get("shot_owner") == self.settings.callsign else f"{view.get('shot_owner', '')} · CALLED COORDINATES", view["shots"], firing=True, revealed=session.get("revealed_enemy_ships", []))
                legend = QLabel("○ White: miss    ✕ Red: hit    S Amber: sunk")
                legend.setAlignment(Qt.AlignmentFlag.AlignCenter)
                box.addWidget(legend)
            self.board_layout.addWidget(host)
        elif view["kind"] == "sea-warfare":
            self._render_sea_warfare(session, view)
        elif view["kind"] == "signal-siege":
            from .games.signal_siege import pack_play, pack_draft
            host = QWidget(); box = QVBoxLayout(host); box.setSpacing(12)
            title = QLabel(f"SIGNAL SIEGE   ·   WAVE {view['wave']}/3")
            title.setStyleSheet("color:#e5b9ff;font-size:18px;font-weight:800;letter-spacing:1px")
            box.addWidget(title)

            boss_frame = QWidget()
            boss_layout = QVBoxLayout(boss_frame); boss_layout.setContentsMargins(12, 10, 12, 10); boss_layout.setSpacing(6)
            boss_frame.setStyleSheet("background: qlineargradient(x1:0, y1:0, x2:1, y2:0, stop:0 #250938, stop:1 #13041d); border: 1px solid #a855f7; border-radius: 12px;")
            boss_label = QLabel(f"◈ CORE BOSS   ·   {view['boss_hp']} / {view['boss_max_hp']} HP")
            boss_label.setStyleSheet("color: #f5d0fe; font-size: 12px; font-weight: 800; letter-spacing: 0.8px;")
            boss_layout.addWidget(boss_label)

            hp_bar = QProgressBar()
            hp_bar.setRange(0, view['boss_max_hp'])
            hp_bar.setValue(view['boss_hp'])
            hp_bar.setTextVisible(False)
            hp_bar.setFixedHeight(8)
            hp_bar.setStyleSheet("QProgressBar { background: #0c0413; border: none; border-radius: 4px; } QProgressBar::chunk { background: qlineargradient(x1:0, y1:0, x2:1, y2:0, stop:0 #d946ef, stop:1 #f43f5e); border-radius: 4px; }")
            boss_layout.addWidget(hp_bar)

            pulse_lbl = QLabel(f"⚡ Pulse: {view['pulse_damage']} dmg · in {view['rounds_until_pulse']} round(s) · Jam {view['jam']}")
            pulse_lbl.setStyleSheet("color: #cbd5e1; font-size: 11px; font-weight: 600;")
            boss_layout.addWidget(pulse_lbl)
            box.addWidget(boss_frame)
            actor_call = session["current_player"] if self.settings.transport == "practice" else self.settings.callsign
            active = not self.settings.observer_mode and session["status"] == "active" and not session["pending_action"] and not session.get("resync_pending") and (self.settings.transport == "practice" or (self.settings.tx_enabled and actor_call == session["current_player"]))
            for station in view["stations"]:
                is_mine = not self.settings.observer_mode and station["callsign"] == actor_call
                st_card = QWidget()
                st_layout = QHBoxLayout(st_card); st_layout.setContentsMargins(10, 6, 10, 6)
                if is_mine:
                    st_card.setStyleSheet("background: qlineargradient(x1:0, y1:0, x2:1, y2:0, stop:0 #062b24, stop:1 #0a1f1e); border: 1px solid #00f5c4; border-radius: 8px;")
                else:
                    st_card.setStyleSheet("background: #0d1522; border: 1px solid #1e2c3e; border-radius: 8px;")
                desc = (f"{station['callsign']}    ♥ {station['hp']}/18     ◈ {station['shield']} shield     ✦ {station['focus']} focus     "
                        f"▤ {station['deck_size']} cards" + ("   [YOUR HAND]" if is_mine else "   ▤ ▤ ▤"))
                row = QLabel(desc)
                row.setStyleSheet("color:#00f5c4;font-size:11px;font-weight:700" if is_mine else "color:#94a3b8;font-size:11px")
                st_layout.addWidget(row)
                box.addWidget(st_card)
            if view["phase"] == "draft":
                box.addWidget(QLabel(f"{session['current_player']} chooses one upgrade for their deck:"))
                row = QHBoxLayout()
                for reward in view["rewards"]:
                    button = QPushButton(f"{reward['name']}\n{reward['description']}\nADD TO DECK +")
                    button.setMinimumSize(150, 115); button.setEnabled(active)
                    button.setStyleSheet("font-size:12px;font-weight:700;color:#f5d0fe;background:qlineargradient(x1:0,y1:0,x2:0,y2:1,stop:0 #271638,stop:1 #150c20);border:1px solid #a855f7;border-radius:12px;padding:8px;")
                    button.clicked.connect(lambda _checked=False, i=reward["slot"]: self._submit_action(pack_draft(i)))
                    row.addWidget(button)
                box.addLayout(row)
            elif view["phase"] == "battle":
                station = next((s for s in view["stations"] if s["callsign"] == actor_call), None) if not self.settings.observer_mode else None
                if station:
                    chooser = QComboBox(); chooser.setObjectName("siegeTarget")
                    for index, ally in enumerate(view["stations"]):
                        chooser.addItem(f"Support target · {ally['callsign']}", index)
                        if ally["callsign"] == actor_call: chooser.setCurrentIndex(index)
                    box.addWidget(chooser)
                    row = QHBoxLayout()
                    for card in station["hand"]:
                        button = QPushButton(f"{card['name']}\n{card['description']}\nPLAY CARD →")
                        button.setMinimumSize(150, 125); button.setEnabled(active)
                        button.setStyleSheet("font-size:12px;font-weight:700;color:#e2e8f0;background:qlineargradient(x1:0,y1:0,x2:0,y2:1,stop:0 #1a273c,stop:1 #0e1724);border:1px solid rgba(0,245,196,0.35);border-radius:12px;padding:8px;")
                        button.clicked.connect(lambda _checked=False, i=card["slot"]: self._submit_action(pack_play(i, chooser.currentData())))
                        row.addWidget(button)
                    box.addLayout(row)
                else:
                    box.addWidget(QLabel("Waiting for another station. Their hand remains face down."))
            else:
                res_lbl = QLabel(f"MISSION {view['result'].upper()}")
                res_lbl.setStyleSheet("color: #00f5c4; font-size: 18px; font-weight: 800;")
                box.addWidget(res_lbl)
            self.board_layout.addWidget(host)
        elif view["kind"] == "piles":
            host = QWidget(); box = QVBoxLayout(host); box.setSpacing(12)
            piles_card = QWidget()
            piles_card.setStyleSheet("background: qlineargradient(x1:0, y1:0, x2:0, y2:1, stop:0 #111a28, stop:1 #080f19); border: 1px solid rgba(100, 160, 240, 0.16); border-radius: 16px; padding: 14px;")
            card_layout = QVBoxLayout(piles_card); card_layout.setSpacing(10)
            for index, count in enumerate(view["piles"]):
                row = QHBoxLayout(); label = QLabel(f"PILE {index+1:02d}")
                label.setObjectName(f"pileRow{index}")
                label.setStyleSheet("color: #38bdf8; font-size: 11px; font-weight: 800; letter-spacing: 1.5px;")
                row.addWidget(label); row.addSpacing(16)
                for _ in range(count):
                    pebble = QLabel("◆")
                    pebble.setStyleSheet("color: #00f5c4; font-size: 22px;" if self.settings.color_scheme != "monochrome" else "color: #eeeeee; font-size: 22px;")
                    row.addWidget(pebble)
                row.addStretch(1)
                cnt_badge = QLabel(str(count))
                cnt_badge.setStyleSheet("color: #94a3b8; font-size: 12px; font-weight: 700; background: #0f1926; border: 1px solid #1e2c3e; border-radius: 6px; padding: 2px 8px;")
                row.addWidget(cnt_badge)
                card_layout.addLayout(row)
            box.addWidget(piles_card)
            controls = QHBoxLayout(); pile = QComboBox(); amount = QSpinBox()
            for i, count in enumerate(view["piles"]):
                pile.addItem(f"Pile {i+1} · {count} remaining", i)
                if count == 0:
                    pile.model().item(i).setEnabled(False)
            first = next((i for i, count in enumerate(view["piles"]) if count), 0)
            pile.setCurrentIndex(first)
            def update_amount(index):
                amount.setRange(1, max(1, view["piles"][index]))
            pile.currentIndexChanged.connect(update_amount)
            update_amount(first)
            take = QPushButton("Take items"); take.setObjectName("primaryButton")
            take.setEnabled(not self.settings.observer_mode and (self.settings.transport == "practice" or self.settings.tx_enabled) and (self.settings.transport == "practice" or session["current_player"] == self.settings.callsign) and session["status"] == "active" and not session["pending_action"] and not session.get("resync_pending"))
            take.clicked.connect(lambda: self._submit_action(bytes((pile.currentIndex(), amount.value()))))
            controls.addWidget(pile); controls.addWidget(amount); controls.addWidget(take); box.addLayout(controls)
            self.board_layout.addWidget(host)
        elif view["kind"] == "word-tiles":
            host = QWidget(); box = QVBoxLayout(host); box.setContentsMargins(0, 0, 0, 0); box.setSpacing(8)
            current = session["current_player"]
            actor = self.settings.callsign
            enabled = (not self.settings.observer_mode and current == actor and session["status"] == "active"
                       and not session["pending_action"] and not session.get("resync_pending")
                       and (self.settings.transport == "practice" or self.settings.tx_enabled))
            key = (session["id"],session["revision"],actor)
            draft = self._word_drafts.setdefault(key, {"start":"H8","direction":"H","word":"","rack":list(view["racks"].get(actor,[]))})
            for old in tuple(self._word_drafts):
                if old[0]==session["id"] and old!=key:
                    del self._word_drafts[old]
            header = QLabel(f"Bag: {view['bag']} · {view['lexicon']} · Open racks")
            header.setObjectName("muted");box.addWidget(header)
            draft_status=QLabel();draft_status.setObjectName("wordDraftStatus")
            draft_status.setTextFormat(Qt.TextFormat.PlainText)
            draft_status.setWordWrap(True);box.addWidget(draft_status)
            stages=QHBoxLayout();stages.setSpacing(6)
            draft_key=QLabel("◇  TEAL DASHED = DRAFT · NOT SENT")
            draft_key.setObjectName("wordDraftLegend")
            draft_key.setStyleSheet("color:#92f2cd;font-weight:700;font-size:10px;")
            committed_key=QLabel("■  TAN SOLID = ON BOARD")
            committed_key.setObjectName("wordCommittedLegend")
            committed_key.setStyleSheet("color:#f4ddac;font-weight:700;font-size:10px;")
            stages.addWidget(draft_key);stages.addWidget(committed_key)
            stages.addStretch(1);box.addLayout(stages)
            grid_host = QWidget();grid=QGridLayout(grid_host);grid.setSpacing(1);grid.setContentsMargins(3,3,3,3)
            grid_host.setStyleSheet("background:#070d16;border:1px solid #315064;border-radius:8px")
            size=max(16,min(28,(self.width()-58)//16))
            grid.addWidget(QLabel(""),0,0)
            for x in range(15):
                lbl=QLabel(chr(65+x));lbl.setStyleSheet("color:#a0b3c6;font-size:9px")
                grid.addWidget(lbl,0,x+1,alignment=Qt.AlignmentFlag.AlignCenter)
            premium_colors={"TW":"#6d204c","DW":"#53235e","TL":"#255577","DL":"#293d60","..":"#161326"}
            cells=[]
            for y in range(15):
                row=QLabel(str(y+1));row.setStyleSheet("color:#a0b3c6;font-size:9px");grid.addWidget(row,y+1,0)
                for x in range(15):
                    i=y*15+x
                    button=WordBoardCell(i);button.setObjectName(f"wordCell{i}");button.setFixedSize(size,size)
                    button.setAccessibleName(f"{chr(65+x)}{y+1}")
                    button.clicked.connect(lambda _=False,x=x,y=y:select_square(x,y))
                    button.dropped.connect(lambda slot,i:add_tile(slot,i))
                    grid.addWidget(button,y+1,x+1);cells.append(button)
            box.addWidget(grid_host,alignment=Qt.AlignmentFlag.AlignHCenter)
            legend=QLabel("★ Center · TW triple word · DW double word · TL triple letter · DL double letter")
            legend.setObjectName("muted");legend.setWordWrap(True);box.addWidget(legend)
            rack_label=QLabel("Your rack · click or drag tiles");rack_label.setObjectName("cardTitle");box.insertWidget(1,rack_label)
            rack_row=QHBoxLayout();rack_row.setSpacing(3);rack_buttons=[]
            for slot in range(7):
                button=WordRackTile(slot);button.setObjectName(f"wordRack{slot}");button.setMinimumWidth(25)
                button.setStyleSheet("QPushButton{padding:4px;background:#e6ddff;color:#201530;font-weight:800;border:1px solid #ab8de2;border-radius:4px} QPushButton:disabled{background:#263444;color:#8393a6}")
                button.clicked.connect(lambda _=False,slot=slot:add_tile(slot));rack_row.addWidget(button);rack_buttons.append(button)
            box.insertLayout(2,rack_row)
            for player,rack in view["racks"].items():
                if player!=actor:
                    label=QLabel(f"{player} · "+ "  ".join(rack));label.setWordWrap(True);label.setObjectName("muted");box.addWidget(label)
            form=QGridLayout()
            start=QLineEdit(draft["start"]);start.setObjectName("wordStart");start.setMaxLength(3)
            direction=QComboBox();direction.setObjectName("wordDirection");direction.addItem("Across","H");direction.addItem("Down","V");direction.setCurrentIndex(direction.findData(draft["direction"]))
            word=QLineEdit(draft["word"]);word.setObjectName("wordText");word.setPlaceholderText("Word · {A} for blank")
            place=QPushButton("Submit word");place.setObjectName("wordPlace")
            place.setToolTip("This is the step that submits your proposed word to the table")
            form.addWidget(start,0,0);form.addWidget(direction,0,1);form.addWidget(word,1,0,1,2);form.addWidget(place,2,0,1,2);box.addLayout(form)
            options=QHBoxLayout()
            undo=QPushButton("Undo tile");undo.setObjectName("wordUndo")
            clear=QPushButton("Clear");clear.setObjectName("wordClear")
            shuffle=QPushButton("Shuffle rack");shuffle.setObjectName("wordShuffle")
            for button in (undo,clear,shuffle):
                button.setStyleSheet("padding:5px");options.addWidget(button)
            box.addLayout(options)
            note=QLabel();note.setObjectName("wordPreview");note.setWordWrap(True);note.setTextFormat(Qt.TextFormat.PlainText);box.addWidget(note)
            for control in (start,direction,word,undo,clear,shuffle):
                control.setEnabled(enabled)
            def update():
                draft.update(start=start.text(),direction=direction.currentData(),word=word.text())
                preview=positions(start.text(),direction.currentData(),word.text())
                selected=positions(start.text(),direction.currentData(),"A")
                for i,button in enumerate(cells):
                    tile=view["cells"][i];token=preview.get(i)
                    letter=token.strip("{}") if token else ""
                    conflict=bool(token and tile and (tile.upper()!=letter or token.startswith("{")))
                    color="#e6ddff" if tile else premium_colors[view["premiums"][i]]
                    fg="#201530" if tile else "#d2deeb"
                    border="#4b3865"
                    ghost=bool(token and not tile)
                    if token:
                        border="#fb7185" if conflict else "#34d399"
                        if ghost:color="#16434f";fg="#f3fffa"
                    elif i in selected:border="#38bdf8"
                    button.setText(tile or (letter.lower() if token and token.startswith("{") else letter) or ("★" if i==112 else view["premiums"][i]))
                    border_kind="dashed" if ghost else "solid"
                    button.setStyleSheet(f"QPushButton{{padding:0;font-size:{11 if size>=24 else 8}px;font-weight:700;background:{color};color:{fg};border:{2 if ghost or conflict or i in selected else 1}px {border_kind} {border};border-radius:3px}}")
                    button.setToolTip(("DRAFT — not submitted" if ghost else "Committed tile — on the board" if tile else "Empty square"))
                    button.setEnabled(enabled)
                remaining=used_tiles(start.text(),direction.currentData(),word.text(),view["cells"])
                for i,button in enumerate(rack_buttons):
                    letter=draft["rack"][i] if i<len(draft["rack"]) else "·"
                    consumed=letter in remaining
                    if consumed:remaining.remove(letter)
                    button.setText(letter);button.setEnabled(enabled and not consumed and letter!="·")
                place.setEnabled(False)
                place.setText("Submit word")
                draft_tiles=sum(not view["cells"][i] for i in preview)
                if not word.text().strip():
                    confirmed=session.get("last_confirmed_word")
                    if confirmed:
                        draft_status.setText(f"✓ COMMITTED TO BOARD · Revision {confirmed['revision']}")
                        draft_status.setStyleSheet("background:#353025;color:#f6dfb4;border:1px solid #b69b6b;border-radius:7px;padding:9px;font-weight:700;")
                        note.setText(f"Your last confirmed word: {confirmed['description']}. Tan tiles are permanent.")
                    else:
                        draft_status.setText("NO DRAFT · Choose a square and build a word")
                        draft_status.setStyleSheet("background:#172638;color:#d4e1ec;border:1px solid #456076;border-radius:7px;padding:9px;font-weight:700;")
                        note.setText("Click or drag rack tiles, or type a word. Nothing transmits until you press Submit word.")
                    return
                draft_status.setText(f"◇ DRAFT — NOT SUBMITTED · {draft_tiles} proposed tile{'s' if draft_tiles!=1 else ''}")
                draft_status.setStyleSheet("background:#12372f;color:#acffdf;border:2px dashed #35d1a4;border-radius:7px;padding:9px;font-weight:800;")
                if not enabled:
                    note.setText("Draft only · Waiting for your turn. Nothing has been sent.")
                    return
                try:
                    game=self.engine.registry.by_id(session["game_id"])
                    result=preview_word(game,self._word_state(session),tuple(session["players"]),actor,start.text(),direction.currentData(),word.text())
                    note.setText(f"Legal word · {result['score']} points available. Submit to lock these tiles onto the board.")
                    place.setText(f"Submit word · +{result['score']} points")
                    place.setEnabled(True)
                except ValueError as exc:
                    note.setText(f"Not ready to submit: {exc}. Keep editing; draft tiles are not on the board.")
            def select_square(x,y):
                start.setText(f"{chr(65+x)}{y+1}")
            def add_tile(slot,target=None):
                if not enabled or not 0<=slot<len(draft["rack"]) or not rack_buttons[slot].isEnabled():return
                letter=draft["rack"][slot]
                if letter=="?":
                    from PySide6.QtWidgets import QInputDialog
                    letter,ok=QInputDialog.getText(self,"Blank tile","Assign a letter A–Z")
                    letter=letter.strip().upper()
                    if not ok or len(letter)!=1 or not "A"<=letter<="Z":return
                    letter="{"+letter+"}"
                if target is not None:
                    try:
                        origin,placed=drop_rack_tile(start.text(),direction.currentData(),word.text(),letter,view["cells"],target)
                    except ValueError as exc:note.setText(str(exc));return
                    start.setText(origin);word.setText(placed)
                else:word.setText(append_rack_tile(start.text(),direction.currentData(),word.text(),letter,view["cells"]))
            def undo_tile():
                import re
                tokens=re.findall(r"\{[A-Z]\}|[A-Z]",word.text().upper())
                while tokens:
                    before=positions(start.text(),direction.currentData(),"".join(tokens))
                    last=next(reversed(before),None)
                    tokens.pop()
                    if last is not None and not view["cells"][last]:break
                word.setText("".join(tokens))
            def shuffle_rack():
                random.shuffle(draft["rack"]);update()
            undo.clicked.connect(undo_tile);clear.clicked.connect(word.clear);shuffle.clicked.connect(shuffle_rack)
            for control,signal in ((start,start.textChanged),(word,word.textChanged),(direction,direction.currentIndexChanged)):
                signal.connect(update)
            place.clicked.connect(lambda:self._submit_word_placement(session,start.text(),direction.currentData(),word.text()))
            extras=QGridLayout();exchange_text=QLineEdit();exchange_text.setObjectName("wordExchangeTiles");exchange_text.setPlaceholderText("Exchange letters · ? blank")
            exchange=QPushButton("Exchange");exchange.setObjectName("wordExchange");exchange.setEnabled(enabled and view["bag"]>=7)
            exchange.clicked.connect(lambda:self._submit_word_exchange(session,exchange_text.text()))
            pass_turn=QPushButton("Pass");pass_turn.setEnabled(enabled);pass_turn.clicked.connect(lambda:self._submit_action(b"\x01"))
            extras.addWidget(exchange_text,0,0,1,2);extras.addWidget(exchange,1,0);extras.addWidget(pass_turn,1,1);box.addLayout(extras)
            update()
            self.board_layout.addWidget(host)
        else:
            panel = QWidget(); box = QVBoxLayout(panel)
            summary = QLabel(str(view)); summary.setWordWrap(True); box.addWidget(summary)
            box.addWidget(QLabel("Plugin action · hexadecimal bytes"))
            raw = QLineEdit(); raw.setPlaceholderText("e.g. 0102")
            send = QPushButton("Submit action"); send.setObjectName("primaryButton")
            send.setEnabled(not self.settings.observer_mode and (self.settings.transport == "practice" or self.settings.tx_enabled) and (self.settings.transport == "practice" or session["current_player"] == self.settings.callsign) and session["status"] == "active" and not session.get("resync_pending"))
            send.clicked.connect(lambda: self._submit_hex_action(raw.text()))
            box.addWidget(raw); box.addWidget(send); self.board_layout.addWidget(panel)

    def _render_classic_fleet_setup(self, session, box):
        from .games.battleship import FLEET
        sid = session["id"]
        draft = self._battleship_drafts.setdefault(sid, FleetDraft())
        if isinstance(draft, list):
            draft = FleetDraft(ships=[ship[:] for ship in draft])
            self._battleship_drafts[sid] = draft
        editable = (session["status"] == "active" and not session.get("resync_pending")
                    and not session.get("pending_action") and
                    (self.settings.transport == "practice" or self.settings.tx_enabled))
        host = QWidget(); host.setObjectName("classicFleetSetup")
        layout = QVBoxLayout(host); layout.setContentsMargins(0, 0, 0, 0); layout.setSpacing(6)
        prompt = QLabel(); prompt.setObjectName("fleetPrompt"); prompt.setWordWrap(True)
        prompt.setStyleSheet("font-size:14px;font-weight:700;color:#7dd3fc")
        layout.addWidget(prompt)
        orientation = QPushButton(); orientation.setObjectName("fleetRotate"); orientation.setCheckable(True)
        orientation.setChecked(draft.vertical); orientation.setToolTip("Rotate the next ship (R)")
        undo = QPushButton("Undo"); undo.setObjectName("fleetUndo")
        randomize = QPushButton("Randomize"); randomize.setObjectName("fleetRandomize")
        clear = QPushButton("Clear"); clear.setObjectName("fleetClear")
        controls = QGridLayout(); controls.setSpacing(5)
        for i, button in enumerate((orientation, undo, randomize, clear)):
            controls.addWidget(button, i // 2, i % 2)
        layout.addLayout(controls)
        board = QWidget(); grid = QGridLayout(board); grid.setSpacing(2); grid.setContentsMargins(5, 5, 5, 5)
        board.setSizePolicy(QSizePolicy.Policy.Fixed, QSizePolicy.Policy.Fixed)
        board.setStyleSheet("QWidget {background:#07141e;border:1px solid #244456;border-radius:6px}")
        # Fit the entire grid horizontally even in the compact Table tab.
        cell_size = max(18, min(28, (self.width() - 104) // 11))
        _add_radar_coordinates(grid, cell_size)
        layout.addWidget(board, 0, Qt.AlignmentFlag.AlignHCenter)
        roster = QLabel(); roster.setObjectName("fleetRoster"); roster.setWordWrap(True); roster.setTextFormat(Qt.TextFormat.PlainText)
        layout.addWidget(roster)
        tip = QLabel("Green preview: fits · Red: blocked. Your ship positions stay private.")
        tip.setObjectName("muted"); tip.setWordWrap(True); layout.addWidget(tip)
        deploy = QPushButton("Deploy fleet"); deploy.setObjectName("fleetDeploy")
        deploy.setProperty("primaryButton", True); deploy.setStyleSheet(
            "QPushButton:enabled{background:#00cfa5;color:#062620;font-weight:800}"
            "QPushButton:disabled{background:#1d2b39;color:#8b9db0}")
        layout.addWidget(deploy)
        buttons = []; hovered = [None]; saving = [sid in self._fleet_deployments]
        sprites = []
        def paint(cell=None):
            hovered[0] = cell
            footprint, valid = draft.preview(cell) if cell is not None else ([], False)
            occupied = {c for ship in draft.ships for c in ship}
            for i, btn in enumerate(buttons):
                val = "■" if i in occupied else "□"
                btn.setText(val)
                _style_naval_button(btn, val, enabled=editable and not draft.complete, cell_size=cell_size)
                btn.setProperty("preview", "")
                if i in footprint:
                    color = "#38e8b0" if valid else "#fb6475"
                    bg = "#17483e" if valid else "#592331"
                    btn.setProperty("preview", "valid" if valid else "invalid")
                    btn.setStyleSheet(f"QPushButton{{background:{bg};color:{color};border:2px solid {color};border-radius:4px;padding:0;}}")
                btn.setEnabled(editable and not draft.complete and not saving[0])
            for sprite in sprites:
                sprite.raise_()
            if not valid:
                for i in footprint:
                    buttons[i].raise_()
        def redraw():
            for sprite in sprites:
                grid.removeWidget(sprite); sprite.setParent(None); sprite.deleteLater()
            sprites.clear()
            _draw_naval_fleet(grid, draft.ships, cell_size, 2, classic=True)
            sprites.extend(board.findChildren(QLabel, "navalShipSprite"))
            n = len(draft.ships)
            prompt.setText(f"Place {CLASSIC_NAMES[n]} · {FLEET[n]} squares ({n+1}/5)" if not draft.complete else "Fleet ready — deploy when you're happy with it")
            orientation.setText(("Vertical" if draft.vertical else "Horizontal") + " · R")
            orientation.setEnabled(editable and not draft.complete and not saving[0])
            undo.setEnabled(editable and draft.can_undo and not saving[0])
            randomize.setEnabled(editable and not saving[0]); clear.setEnabled(editable and bool(draft.ships) and not saving[0])
            deploy.setEnabled(editable and draft.complete and not saving[0])
            roster.setText("  ·  ".join(f"{'✓' if i < n else '○'} {name} ({length})" for i, (name, length) in enumerate(zip(CLASSIC_NAMES, FLEET))))
            paint(hovered[0])
        def place(cell):
            if editable and not saving[0] and draft.place(cell):
                redraw()
        def rotate(value):
            draft.vertical = value
            orientation.setText(("Vertical" if value else "Horizontal") + " · R")
            paint(hovered[0])
        for i in range(100):
            button = FleetPlacementCell(i); buttons.append(button)
            button.setToolTip(f"{chr(65+i%10)}{i//10+1}")
            button.hovered.connect(paint); button.departed.connect(lambda: paint(None))
            button.clicked.connect(lambda _=False, cell=i: place(cell))
            grid.addWidget(button, i//10+1, i%10+1)
        orientation.toggled.connect(rotate)
        shortcut = QShortcut(QKeySequence("R"), host)
        shortcut.setContext(Qt.ShortcutContext.WidgetWithChildrenShortcut)
        shortcut.activated.connect(lambda: orientation.click() if orientation.isEnabled() else None)
        undo.clicked.connect(lambda: (draft.undo(), redraw()))
        randomize.clicked.connect(lambda: (draft.randomize(), redraw()))
        clear.clicked.connect(lambda: (draft.clear(), redraw()))
        def save():
            if saving[0] or sid in self._fleet_deployments or not draft.complete or not editable:
                return
            saving[0] = True; self._fleet_deployments.add(sid); redraw()
            ships = [s[:] for s in draft.ships]
            def done(_):
                self._fleet_deployments.discard(sid)
                self._battleship_drafts.pop(sid, None)
                self._board_signature = None
            def failed(error):
                self._fleet_deployments.discard(sid)
                saving[0] = False
                if self.selected_id == sid:
                    self._board_signature = None; self._show_session(sid)
                    QMessageBox.warning(self, "Fleet placement", error)
            self._run(partial(self.engine.place_battleship_fleet, sid, ships), done, failed)
        deploy.clicked.connect(save)
        redraw()
        box.addWidget(host)

    def _render_sea_warfare(self, session: dict, view: dict):
        host = QWidget(); box = QVBoxLayout(host); box.setSpacing(4)
        active = (not self.settings.observer_mode and session["status"] == "active"
                  and view["phase"] == "call" and session["current_player"] == self.settings.callsign
                  and not session["pending_action"] and not session.get("resync_pending")
                  and (self.settings.transport == "practice" or self.settings.tx_enabled))
        rules = QLabel("⚓ CARRIER: 50% block roll  ·  BATTLESHIP: adjacent double shot\n"
                       "⚓ CRUISER: one free move  ·  DESTROYER: disarms one mine\n"
                       "⚓ SUBMARINE: one sonar row  ·  PATROL BOAT: optional hidden mine")
        rules.setStyleSheet("background: rgba(0, 245, 196, 0.05); border: 1px solid rgba(0, 245, 196, 0.2); border-radius: 10px; padding: 10px 14px; color: #7dd3fc; font-size: 11px; line-height: 1.5;")
        rules.setWordWrap(True)
        rules.hide()
        phase_badge = QLabel(f"◈ {session['current_player']}  ·  {view['phase'].upper()}")
        phase_badge.setStyleSheet("background: rgba(0, 245, 196, 0.08); border: 1px solid rgba(0, 245, 196, 0.25); border-radius: 8px; padding: 6px 12px; color: #00f5c4; font-size: 11px; font-weight: 800; letter-spacing: 1px;")
        rules_toggle = QPushButton("ⓘ Rules")
        rules_toggle.setCheckable(True)
        rules_toggle.setMaximumWidth(88)
        rules_toggle.toggled.connect(lambda expanded: (rules.setVisible(expanded), rules_toggle.setText("Hide rules" if expanded else "ⓘ Rules")))
        phase_row = QHBoxLayout(); phase_row.setContentsMargins(0, 0, 0, 0); phase_row.setSpacing(6)
        phase_row.addWidget(phase_badge, 1); phase_row.addWidget(rules_toggle)
        box.addLayout(phase_row)
        box.addWidget(rules)

        # Size the 10x10 playfield against the actual available viewport so
        # setup instructions cannot push it below the fold on short windows.
        wide = self.width() >= 1180
        naval_cell_size = 26 if wide else max(18, min(28, (self.width() - 95) // 11,
                                                       (self.board_scroll.viewport().height() - 110) // 11))

        def refresh_board():
            self._board_signature = None
            self._show_session(session["id"])

        def grid_widget(cells, enabled=False, handler=None, marks=None, fleet=None, board_role=""):
            board = QWidget(); grid = QGridLayout(board); grid.setSpacing(1); grid.setContentsMargins(4, 4, 4, 4)
            board.setSizePolicy(QSizePolicy.Policy.Fixed, QSizePolicy.Policy.Fixed)
            board.setStyleSheet("QWidget { background: qradialgradient(cx:0.5, cy:0.5, radius:0.8, fx:0.5, fy:0.5, stop:0 #0a1b28, stop:0.7 #06121c, stop:1 #030a10); border: 1px solid rgba(0, 245, 196, 0.22); border-radius: 12px; }")
            _add_radar_coordinates(grid, naval_cell_size, responsive=True)
            for index in range(100):
                mark = (marks or {}).get(index)
                txt = "■" if index in cells else "□"
                button = QPushButton(txt); button.setFixedSize(naval_cell_size, naval_cell_size)
                if board_role:button.setObjectName(f"naval{board_role.title()}{index}")
                button.setProperty("adaptiveRadarCell", True)
                _style_naval_button(button, txt, enabled=bool(enabled and handler is not None),
                                    cell_size=naval_cell_size)
                button.setEnabled(enabled and handler is not None)
                if handler is not None:
                    button.clicked.connect(lambda _=False, cell=index: handler(cell))
                grid.addWidget(button, (index // 10) + 1, (index % 10) + 1)
            _draw_naval_fleet(grid, fleet, naval_cell_size, 1)
            for index, mark in (marks or {}).items():
                token = QLabel(mark); token.setAlignment(Qt.AlignmentFlag.AlignCenter)
                token.setStyleSheet(f"color:{'#ffffff' if mark == '○' else '#ff6475' if mark == '×' else '#ffd080'};font-size:17px;font-weight:800;background:transparent")
                token.setAttribute(Qt.WidgetAttribute.WA_TransparentForMouseEvents)
                grid.addWidget(token, (index // 10) + 1, (index % 10) + 1)
            return board

        if view["phase"] == "setup" and not session.get("private_fleet"):
            fleet_sizes = (5, 4, 3, 3, 3, 2)
            draft = self._battleship_drafts.setdefault(session["id"],
                     {"ships": [], "mine": None, "mine_done": False, "decoy": None, "decoy_done": False})
            if isinstance(draft, list):
                draft = {"ships": draft, "mine": None, "mine_done": False, "decoy": None, "decoy_done": False}
                self._battleship_drafts[session["id"]] = draft
            ships = draft["ships"]
            vertical = QCheckBox("Place vertically")

            def finish_setup():
                try:
                    self.engine.place_battleship_fleet(session["id"], ships,
                        [] if draft["mine"] is None else [draft["mine"]],
                        [] if draft["decoy"] is None else [draft["decoy"]])
                    self._battleship_drafts.pop(session["id"], None)
                    refresh_board()
                except ValueError as exc:
                    QMessageBox.warning(self, "Fleet placement", str(exc))

            if len(ships) < len(fleet_sizes):
                index = len(ships); size = fleet_sizes[index]
                vertical.setStyleSheet("color:#cbd5e1;font-size:11px;font-weight:600")
                prompt_row = QHBoxLayout(); prompt_row.setContentsMargins(0, 0, 0, 0)
                prompt_row.addWidget(QLabel(f"Place vessel {index+1} of 6 · length {size}")); prompt_row.addStretch(1); prompt_row.addWidget(vertical)
                box.addLayout(prompt_row)
                occupied = set(sum(ships, []))
                def place_ship(cell):
                    row, col = divmod(cell, 10); is_vertical = vertical.isChecked()
                    cells = [(row+j)*10+col if is_vertical else row*10+col+j for j in range(size)]
                    if ((is_vertical and row+size > 10) or (not is_vertical and col+size > 10)
                            or occupied.intersection(cells)):
                        return
                    ships.append(cells)
                    if len(ships) == len(fleet_sizes) and draft["mine_done"] and draft["decoy_done"]:
                        finish_setup()
                    else:
                        refresh_board()
                box.addWidget(grid_widget(occupied, active, place_ship, fleet=ships),
                              0, Qt.AlignmentFlag.AlignHCenter)
            elif not draft["mine_done"]:
                box.addWidget(QLabel("Optional: place one hidden mine on the patrol boat."))
                skip = QPushButton("Skip mine"); skip.clicked.connect(lambda: (draft.update(mine_done=True), refresh_board())); box.addWidget(skip)
                patrol = set(ships[5])
                def place_mine(cell):
                    if cell not in patrol: return
                    draft.update(mine=cell, mine_done=True)
                    if draft["decoy_done"]: finish_setup()
                    else: refresh_board()
                box.addWidget(grid_widget(patrol, active, place_mine,
                    marks={} if draft["mine"] is None else {draft["mine"]:"✹"}, fleet=ships),
                    0, Qt.AlignmentFlag.AlignHCenter)
            elif not draft["decoy_done"]:
                box.addWidget(QLabel("Optional: place a one-cell inflatable decoy in open water."))
                skip = QPushButton("Skip decoy")
                def skip_decoy():
                    draft.update(decoy_done=True)
                    finish_setup()
                skip.clicked.connect(skip_decoy); box.addWidget(skip)
                occupied = set(sum(ships, []))
                def place_decoy(cell):
                    if cell in occupied or cell == draft["mine"]: return
                    draft.update(decoy=cell, decoy_done=True)
                    finish_setup()
                setup_marks = {} if draft["mine"] is None else {draft["mine"]:"✹"}
                if draft["decoy"] is not None: setup_marks[draft["decoy"]] = "◉"
                box.addWidget(grid_widget(occupied, active, place_decoy, marks=setup_marks, fleet=ships),
                              0, Qt.AlignmentFlag.AlignHCenter)
        elif view["phase"] == "setup":
            box.addWidget(QLabel("Fleet and optional extras are saved privately · waiting for both stations."))
        else:
            if view["phase"] == "reply":
                box.addWidget(QLabel("Resolving the call against the defender's private fleet."))
            own = set(sum(session.get("private_fleet") or [], []))
            own_marks = {cell: "○" for cell, value in enumerate(view.get("incoming_shots", [])) if value == 1}
            own_marks.update({cell: "×" for cell in session.get("private_hits", [])})
            if session.get("private_deploy"):
                for cell in session["private_deploy"].get("mines", []): own_marks[cell] = "✹"
                for cell in session["private_deploy"].get("decoys", []): own_marks[cell] = "◉"
            status = "Fighter roll spent" if session.get("fighter_used") else "Fighter roll ready (50%)"
            plane = QLabel(status)
            pixmap = QPixmap(str(Path(__file__).with_name("web_assets") / "battleship-fighter.png"))
            if not pixmap.isNull(): plane.setPixmap(pixmap.scaled(32, 38, Qt.AspectRatioMode.KeepAspectRatio, Qt.TransformationMode.SmoothTransformation))
            boards_host = QWidget(); boards_host.setObjectName("seaBoards")
            boards = QBoxLayout(QBoxLayout.Direction.LeftToRight if wide else QBoxLayout.Direction.TopToBottom, boards_host)
            boards.setContentsMargins(0, 0, 0, 0); boards.setSpacing(12)
            box.addWidget(boards_host)
            own_panel = QWidget(); own_panel.setObjectName("seaOwnPanel")
            own_column = QVBoxLayout(own_panel); own_column.setContentsMargins(0, 0, 0, 0); own_column.setSpacing(5)
            own_heading = QLabel("YOUR FLEET · INCOMING FIRE")
            own_heading.setObjectName("seaOwnHeading")
            own_heading.setStyleSheet("color:#38bdf8;font-size:11px;font-weight:800")
            own_column.addWidget(own_heading)
            own_column.addWidget(plane)
            own_column.addWidget(grid_widget(own, marks=own_marks, fleet=session.get("private_fleet"), board_role="incoming"),
                                 0, Qt.AlignmentFlag.AlignHCenter)
            if session.get("private_fleet"):
                own_column.addWidget(QLabel(f"{sum(not set(ship) <= set(session.get('private_hits',[])) for ship in session['private_fleet'])} / 6 ships afloat"))
            boards.addWidget(own_panel)

            mode = QComboBox(); mode.addItem("One shot", "shot")
            seat = session["players"].index(self.settings.callsign) if self.settings.callsign in session["players"] else 0
            used = view["used"][seat]
            own_fleet = session.get("private_fleet") or []
            private_hits = set(session.get("private_hits", []))
            sunk = lambda n: len(own_fleet) > n and all(c in private_hits for c in own_fleet[n])
            if not (used & 1) and not sunk(1): mode.addItem("Battleship double shot · once", "double")
            if not (used & 2) and not sunk(4): mode.addItem("Submarine sonar · once", "sonar")
            box.addWidget(mode)
            scan_row = QHBoxLayout(); row_choice = QComboBox()
            for row in range(10): row_choice.addItem(f"Scan row {row+1}", row)
            scan = QPushButton("Run sonar"); scan.setEnabled(active); scan.clicked.connect(lambda: self._submit_action(bytes((190 + row_choice.currentData(),))))
            scan_row.addWidget(row_choice); scan_row.addWidget(scan); box.addLayout(scan_row)
            enemy_buttons = []
            def update_mode(*_):
                sonar_mode = mode.currentData() == "sonar"
                scan.setVisible(sonar_mode); row_choice.setVisible(sonar_mode)
                for index, item in enumerate(enemy_buttons):
                    col = index % 10
                    enabled = active and view["shots"][index] == 0 and not sonar_mode
                    if mode.currentData() == "double":
                        enabled = enabled and col < 9 and view["shots"][index+1] == 0
                    item.setEnabled(enabled)
                    if view["shots"][index] == 0:
                        _style_naval_button(item, "□", enabled=enabled, cell_size=naval_cell_size)
            mode.currentIndexChanged.connect(update_mode); update_mode()
            if any(value != 255 for value in view.get("sonar", [])):
                sonar_text = " · ".join(f"Row {i+1}: {('clear','faint','strong')[value]}" for i, value in enumerate(view["sonar"]) if value != 255)
                box.addWidget(QLabel("Sonar · " + sonar_text))

            move_row = QHBoxLayout(); vessel = QComboBox()
            for name in ("Carrier", "Battleship", "Cruiser", "Destroyer", "Submarine", "Patrol boat"): vessel.addItem(name)
            direction = QComboBox()
            for name in ("Up", "Down", "Left", "Right"): direction.addItem(name)
            move = QPushButton("Move vessel"); seat = session["players"].index(self.settings.callsign)
            supplies = view["moves"][seat]
            def update_move(*_):
                ship = vessel.currentIndex()
                move.setEnabled(active and not sunk(ship) and (not (used & 4) if ship == 2 else supplies > 0))
            vessel.currentIndexChanged.connect(update_move); update_move()
            move.clicked.connect(lambda: self._submit_action(bytes((200 + vessel.currentIndex()*4 + direction.currentIndex(),))))
            move_row.addWidget(vessel); move_row.addWidget(direction); move_row.addWidget(move); box.addLayout(move_row)

            enemy_panel = QWidget(); enemy_panel.setObjectName("seaEnemyPanel")
            enemy_column = QVBoxLayout(enemy_panel)
            enemy_column.setContentsMargins(0, 0, 0, 0); enemy_column.setSpacing(5)
            enemy_header = QLabel("ENEMY WATERS · YOUR SHOTS")
            enemy_header.setStyleSheet("color:#f43f5e;font-size:11px;font-weight:800;letter-spacing:1px")
            enemy_column.addWidget(enemy_header)
            def fire(cell):
                action_mode = mode.currentData()
                if action_mode == "sonar": return
                if action_mode == "double":
                    if cell % 10 > 8 or view["shots"][cell+1] != 0: return
                    code = 100 + (cell//10)*9 + cell%10
                else: code = cell
                self._submit_action(bytes((code,)))
            marked = {i: "○" if v == 1 else "×" for i,v in enumerate(view["shots"]) if v}
            revealed = session.get("revealed_enemy_ships", [])
            enemy_fleet = [[] for _ in range(6)]
            for ship in revealed:
                enemy_fleet[ship["id"]] = ship["cells"]
                for cell in ship["cells"]:
                    marked[cell] = "S"
            enemy_board = grid_widget(set(), active and view["phase"] == "call", fire,
                                      marks=marked, fleet=enemy_fleet, board_role="enemy")
            enemy_buttons[:] = [enemy_board.findChild(QPushButton, f"navalEnemy{i}") for i in range(100)]
            enemy_column.addWidget(enemy_board, 0, Qt.AlignmentFlag.AlignHCenter)
            enemy_column.addWidget(QLabel(f"{len(revealed)} confirmed enemy ship(s) sunk · ○ miss · × hit · S sunk"))
            boards.addWidget(enemy_panel)
            update_mode()
            box.addWidget(QLabel(f"Supplies: {supplies} · Sonar and salvo are single-use abilities"))
        self.board_layout.addWidget(host)

    def _fit_sea_layout(self):
        pair=self.board_scroll.findChild(QWidget,"seaBoards") if hasattr(self,"board_scroll") else None
        if not pair or not pair.layout():return
        desired=QBoxLayout.Direction.LeftToRight if self.width()>=1180 else QBoxLayout.Direction.TopToBottom
        if pair.layout().direction()!=desired:
            pair.layout().setDirection(desired)
            pair.layout().invalidate()
            pair.adjustSize()

    def _fit_scorched_layout(self):
        host = self.board_scroll.findChild(QWidget, "scorchedHost")
        if not host:
            return
        compact = self.board_scroll.viewport().width() < 620
        layout = host.layout()
        column = host.findChild(QWidget, "scorchedMapColumn")
        scroll = host.findChild(QScrollArea, "scorchedControlsScroll")
        if not column or not scroll:
            return
        layout.setDirection(QBoxLayout.Direction.TopToBottom if compact else QBoxLayout.Direction.LeftToRight)
        column.setMinimumHeight(290 if compact else 0)
        column.setMaximumHeight(320 if compact else 16777215)
        scroll.setMinimumHeight(scroll.widget().sizeHint().height()+8 if compact else 0)
        layout.setStretch(0, 1 if compact else 4)
        layout.setStretch(1, 0 if compact else 2)

    def _render_scorched(self, session: dict, view: dict):
        """Native artillery controls; only two-byte moves enter the shared engine."""
        host = QWidget(); host.setObjectName("scorchedHost"); layout = QBoxLayout(QBoxLayout.Direction.LeftToRight, host); layout.setContentsMargins(0, 0, 0, 0)
        view = session.get("animation_view", view)
        shot_key = (session["id"], session.get("animation_revision", session["revision"]))
        animate = bool(view.get("impact") and self._last_scorched_animation_key != shot_key)
        if animate:
            self._last_scorched_animation_key = shot_key
            self._scorched_started = time.monotonic()
        battlefield = ScorchedBattlefield(view)
        started = getattr(self, "_scorched_started", 0)
        if view.get("impact") and time.monotonic() - started < 4.4:
            battlefield.replay(started=started)
        # Maintain a consistent, readable vertical view while letting the
        # extra horizontal world extend beyond the desktop viewport.
        camera_key = session["id"]
        camera = self._scorched_camera.setdefault(camera_key, {"scale":14, "center":None, "follow":True})
        scene_scale = camera["scale"]
        battlefield.setFixedSize(view["width"] * scene_scale, view["sky_height"] * scene_scale)
        map_scroll = BattleMapScroll(); map_scroll.setObjectName("battlefieldScroll")
        map_scroll.viewport().setObjectName("scorchedViewport")
        map_scroll.setWidgetResizable(False); map_scroll.setWidget(battlefield)
        map_scroll.setFrameShape(QFrame.Shape.NoFrame)
        map_scroll.setToolTip("WASD / arrows to pan · click to center · drag to explore")
        map_scroll.follow_shot = camera["follow"]
        def save_camera():
            if not map_scroll.viewport().width() or not battlefield.width():
                return
            camera["center"] = ((map_scroll.horizontalScrollBar().value()+map_scroll.viewport().width()/2)/battlefield.width(),
                                (map_scroll.verticalScrollBar().value()+map_scroll.viewport().height()/2)/battlefield.height())
            camera["follow"] = map_scroll.follow_shot

        def follow_position(x, y):
            if map_scroll.follow_shot:
                map_scroll.ensureVisible(int(x * camera["scale"]),
                    int((battlefield.view["sky_height"] - y) * camera["scale"]),
                    max(1, map_scroll.viewport().width() // 3), max(1, map_scroll.viewport().height() // 3))
        battlefield.shot_position.connect(follow_position)
        map_column = QWidget(); map_column.setObjectName("scorchedMapColumn"); map_layout = QVBoxLayout(map_column); map_layout.setContentsMargins(0, 0, 0, 0)
        mini = ScorchedMinimap(view, map_scroll)
        map_layout.addWidget(mini)
        nav = QHBoxLayout(); nav.setSpacing(4)
        own = QPushButton("My tank"); own.setObjectName("scorchedCenterOwn")
        enemy = QPushButton("Opponent"); enemy.setObjectName("scorchedCenterEnemy")
        zoom_out = QPushButton("−"); zoom_out.setObjectName("scorchedZoomOut"); zoom_out.setMaximumWidth(38)
        zoom_in = QPushButton("+"); zoom_in.setObjectName("scorchedZoomIn"); zoom_in.setMaximumWidth(38)
        zoom_label = QLabel(f"{round(scene_scale/14*100)}%"); zoom_label.setObjectName("scorchedZoomLabel")
        for button in (own, enemy, zoom_out, zoom_in):
            button.setStyleSheet("padding:5px 7px")
        zoom_label.setAlignment(Qt.AlignmentFlag.AlignCenter)
        zoom_label.setFixedWidth(43)
        for button in (own, enemy, zoom_out, zoom_label, zoom_in):
            nav.addWidget(button)
        map_layout.addLayout(nav)
        follow = QCheckBox("Follow shots"); follow.setObjectName("scorchedFollow"); follow.setChecked(map_scroll.follow_shot)
        hint = QLabel("Drag map / minimap · WASD to pan"); hint.setObjectName("muted"); hint.setWordWrap(True)
        nav_help = QHBoxLayout(); nav_help.addWidget(follow); nav_help.addWidget(hint, 1); map_layout.addLayout(nav_help)
        def set_follow(value):
            map_scroll.follow_shot = value; camera["follow"] = value
        follow.toggled.connect(set_follow)
        def manual():
            follow.setChecked(False); camera["follow"] = False
        map_scroll.manual_pan.connect(manual)
        def center_tank(target):
            if target:
                map_scroll.center_fraction(target["x"]/battlefield.view["width"],
                    (battlefield.view["sky_height"]-target["world_y"])/battlefield.view["sky_height"])
                save_camera()
        own_tank = next((t for t in view["tanks"] if t["player"] == self.settings.callsign), None)
        opponent = next((t for t in view["tanks"] if t["player"] != self.settings.callsign), None)
        if not own_tank:
            own.setText("Tank 1"); enemy.setText("Tank 2")
            own_tank, opponent = view["tanks"]
        own.clicked.connect(lambda: center_tank(own_tank)); enemy.clicked.connect(lambda: center_tank(opponent))
        def zoom(delta):
            save_camera()
            center = camera["center"]
            camera["scale"] = max(8, min(24, camera["scale"]+delta))
            battlefield.setFixedSize(battlefield.view["width"]*camera["scale"], battlefield.view["sky_height"]*camera["scale"])
            zoom_label.setText(f"{round(camera['scale']/14*100)}%")
            if center: map_scroll.center_fraction(*center)
            save_camera()
        zoom_out.clicked.connect(lambda: zoom(-2)); zoom_in.clicked.connect(lambda: zoom(2))
        map_layout.addWidget(map_scroll, 1)
        layout.addWidget(map_column, 4)
        scroll = QScrollArea(); scroll.setObjectName("scorchedControlsScroll")
        scroll.viewport().setObjectName("scorchedControlsViewport")
        scroll.setWidgetResizable(True); scroll.setMinimumWidth(180)
        scroll.setFrameShape(QFrame.Shape.NoFrame)
        controls = QWidget(); controls.setObjectName("scorchedControls"); box = QVBoxLayout(controls)
        box.setContentsMargins(6, 2, 6, 2); box.setSpacing(9)
        map_card = QLabel(f"◈ {view['map_name'].upper()}  ·  TURN {view['round'] + 1}")
        map_card.setStyleSheet("color: #00f5c4; font-size: 11px; font-weight: 800; letter-spacing: 1px;")
        box.addWidget(map_card)
        wind = view["wind"]
        wind_lbl = QLabel(f"WIND  {wind['direction']}  {wind['label'].upper()}")
        wind_lbl.setStyleSheet("background: rgba(56, 189, 248, 0.08); border: 1px solid rgba(56, 189, 248, 0.22); border-radius: 6px; padding: 4px 8px; color: #7dd3fc; font-size: 10px; font-weight: 700;")
        box.addWidget(wind_lbl)
        can_play = (not self.settings.observer_mode and session["status"] == "active"
                    and not session["pending_action"] and not session.get("resync_pending") and
                    session["current_player"] == self.settings.callsign and
                    (self.settings.transport == "practice" or self.settings.tx_enabled))
        actor = self.settings.callsign
        tank = next((item for item in view["tanks"] if item["player"] == actor), None)
        for item in view["tanks"]:
            is_actor = item["player"] == actor
            tank_lbl = QLabel(f"{item['player']}: ¤{item['credits']} · {item['fuel']} fuel · {item['repair_kits']} repairs")
            tank_lbl.setStyleSheet("color: #00f5c4; font-size: 11px; font-weight: 700; background: rgba(0, 245, 196, 0.06); border: 1px solid rgba(0, 245, 196, 0.18); border-radius: 6px; padding: 4px 8px;" if is_actor else "color: #94a3b8; font-size: 11px; background: rgba(255, 255, 255, 0.02); border: 1px solid rgba(255, 255, 255, 0.06); border-radius: 6px; padding: 4px 8px;")
            box.addWidget(tank_lbl)
        weapon = QComboBox(); weapon.setObjectName("scorchedWeapon")
        for item in view["weapons"]:
            stock = tank["ammo"][item["id"]] if tank else 0
            label = f"{item['name']} · {'∞' if item['id'] == 0 else stock} rounds"
            weapon.addItem(label, item["id"])
            weapon.model().item(item["id"]).setEnabled(bool(stock))
            weapon.setItemData(item["id"], f"{item['tag']} · blast {item['radius']:.1f}", Qt.ItemDataRole.ToolTipRole)
        weapon_key = (session["id"], actor)
        selected_weapon = self._scorched_weapons.get(weapon_key, 0)
        if not tank or not tank["ammo"][selected_weapon]:
            selected_weapon = 0
        weapon.setCurrentIndex(weapon.findData(selected_weapon))
        weapon.currentIndexChanged.connect(
            lambda: self._scorched_weapons.__setitem__(weapon_key, int(weapon.currentData())))
        box.addWidget(weapon)
        weapon_info = QLabel(); weapon_info.setObjectName("scorchedWeaponInfo"); weapon_info.setWordWrap(True)
        box.addWidget(weapon_info)
        aim = self._scorched_aim.setdefault(weapon_key, (45, view["max_power"] // view["power_step"]))
        angle_label = QLabel("Angle"); angle_label.setStyleSheet("color:#7dd3fc;font-weight:700")
        angle = QSlider(Qt.Orientation.Horizontal); angle.setObjectName("scorchedAngle")
        angle.setRange(view["min_angle"], view["max_angle"]); angle.setValue(aim[0])
        angle_number = QSpinBox(); angle_number.setObjectName("scorchedAngleNumber")
        angle_number.setRange(angle.minimum(), angle.maximum()); angle_number.setSuffix("°"); angle_number.setValue(angle.value())
        angle_row = QHBoxLayout(); angle_row.addWidget(angle_label); angle_row.addStretch(); angle_row.addWidget(angle_number)
        box.addLayout(angle_row); box.addWidget(angle)
        power_label = QLabel("Power"); power_label.setStyleSheet("color:#00f5c4;font-weight:700")
        power = QSlider(Qt.Orientation.Horizontal); power.setObjectName("scorchedPower")
        step = view["power_step"]
        power.setRange(view["min_power"] // step, view["max_power"] // step); power.setValue(aim[1])
        power_number = QSpinBox(); power_number.setObjectName("scorchedPowerNumber")
        power_number.setRange(view["min_power"],view["max_power"]); power_number.setSingleStep(step)
        power_number.setSuffix("%"); power_number.setValue(power.value()*step)
        power_number.setKeyboardTracking(False)
        power_row = QHBoxLayout(); power_row.addWidget(power_label); power_row.addStretch(); power_row.addWidget(power_number)
        box.addLayout(power_row); box.addWidget(power)
        angle_number.valueChanged.connect(angle.setValue)
        angle.valueChanged.connect(angle_number.setValue)
        def edit_power(value):
            bounded = max(power.minimum(),min(power.maximum(),(value+step//2)//step))
            power.setValue(bounded)
            power_number.blockSignals(True);power_number.setValue(bounded*step);power_number.blockSignals(False)
        power_number.valueChanged.connect(edit_power)
        power.valueChanged.connect(lambda v: power_number.setValue(v*step))
        for control in (weapon, angle, power, angle_number, power_number):
            control.setEnabled(bool(can_play and tank))
        preview_status = QLabel(); preview_status.setObjectName("scorchedPreviewStatus"); preview_status.setWordWrap(True)
        preview_status.setStyleSheet("color:#92a8bc;font-size:11px")
        box.addWidget(preview_status)
        def preview():
            self._scorched_aim[weapon_key] = (angle.value(),power.value())
            item = view["weapons"][int(weapon.currentData())]
            stock = tank["ammo"][item["id"]] if tank else 0
            weapon_info.setText(f"{item['tag'].capitalize()} · {item['damage']} damage · {item['radius']:g} blast radius · " + ("Unlimited" if item["id"] == 0 else f"{stock} in stock"))
            if not can_play or not tank:
                battlefield.set_preview([]); preview_status.setText("Waiting for your turn"); return
            if battlefield._flight_timer.isActive():
                battlefield.set_preview([]); preview_status.setText("Shot replay in progress"); return
            game = self.engine.registry.by_id(session["game_id"])
            saved = game.decode_state(session["state"])
            shot = _trace_shot(saved["terrain"], saved["x"], saved["turn"],
                               int(weapon.currentData()), angle.value(), _wind(saved["map"], saved["round"]), power.value() * step)
            battlefield.set_preview(shot["path"], angle.value(), actor)
            preview_status.setText("Predicted: "+{"tank":"direct hit","terrain":"terrain impact","edge":"leaves battlefield"}[shot["kind"]])
        battlefield.animation_finished.connect(preview)
        power.valueChanged.connect(preview)
        angle.valueChanged.connect(preview)
        weapon.currentIndexChanged.connect(preview)
        def adjust_aim(delta_angle,delta_power):
            if angle.isEnabled():
                angle.setValue(angle.value()+delta_angle)
                power.setValue(power.value()+delta_power)
        map_scroll.aim_adjust.connect(adjust_aim)
        for key, slider, amount in (("Shift+Left",angle,-1),("Shift+Right",angle,1),
                                    ("Shift+Down",power,-1),("Shift+Up",power,1)):
            shortcut=QShortcut(QKeySequence(key),host)
            shortcut.setContext(Qt.ShortcutContext.WidgetWithChildrenShortcut)
            shortcut.activated.connect(lambda slider=slider,amount=amount:slider.setValue(slider.value()+amount) if slider.isEnabled() else None)
        aim_hint=QLabel("Shift + ←/→ angle · Shift + ↑/↓ power"); aim_hint.setObjectName("muted");aim_hint.setWordWrap(True);box.addWidget(aim_hint)
        fire = QPushButton("Fire weapon"); fire.setObjectName("scorchedFire")
        fire.setEnabled(can_play and bool(tank))
        def fire_now():
            if not self.engine or self.selected_id != session["id"] or session["id"] in self._move_jobs:
                return
            live = self.engine.session(session["id"])
            if live["revision"] != session["revision"] or live["current_player"] != actor or live.get("pending_action"):
                return
            action = pack_shot(int(weapon.currentData()), angle.value(), power.value() * view["power_step"])
            game = self.engine.registry.by_id(session["game_id"])
            saved = game.decode_state(session["state"])
            predicted = game.apply_action(saved, tuple(session["players"]), actor, action)
            predicted_view = game.view_model(predicted, tuple(session["players"]))
            self._last_scorched_animation_key = (session["id"], session["revision"] + 1)
            self._scorched_started = time.monotonic()
            battlefield.setFixedSize(predicted_view["width"] * camera["scale"], predicted_view["sky_height"] * camera["scale"])
            battlefield.replay(predicted_view, self._scorched_started)
            fire.setEnabled(False)
            self._submit_action(action)
        fire.clicked.connect(fire_now)
        box.addWidget(fire)
        replay = QPushButton("Instant replay"); replay.setObjectName("scorchedReplay")
        replay.setEnabled(bool(view.get("impact")))
        def replay_last():
            self._scorched_started = time.monotonic()
            follow.setChecked(True)
            battlefield.replay(started=self._scorched_started)
            preview_status.setText("Shot replay in progress")
        replay.clicked.connect(replay_last)
        box.addWidget(replay)
        movement = QHBoxLayout()
        for direction, label in ((0, "◀ Drive"), (1, "Drive ▶")):
            button = QPushButton(label)
            candidate = max(1, min(view["width"] - 2, tank["x"] + (-2 if direction == 0 else 2))) if tank else 0
            other = next((item for item in view["tanks"] if item is not tank), None)
            button.setEnabled(bool(can_play and tank and tank["fuel"] and other and
                                   abs(candidate - other["x"]) >= 6 and candidate != tank["x"]))
            button.clicked.connect(lambda _checked=False, d=direction: self._submit_action(bytes((view["actions"]["drive"], d))))
            movement.addWidget(button)
        box.addLayout(movement)
        repair = QPushButton("Repair +24 HP")
        repair.setEnabled(bool(can_play and tank and tank["repair_kits"] and tank["hp"] < 100))
        repair.clicked.connect(lambda: self._submit_action(bytes((view["actions"]["repair"], 0))))
        shield = QPushButton("Raise shield")
        shield.setEnabled(bool(can_play and tank and not tank["shielded"]))
        shield.clicked.connect(lambda: self._submit_action(bytes((view["actions"]["shield"], 0))))
        box.addWidget(repair); box.addWidget(shield)
        armory = QPushButton(f"Armory · {tank['credits']} credits" if tank else "Armory")
        armory.setObjectName("scorchedArmory"); armory.setEnabled(bool(tank))
        def open_armory():
            dialog = QDialog(self); dialog.setWindowTitle("Scorched Earth · Armory")
            dialog.resize(min(580,self.width()-16),min(600,self.height()-16))
            body = QVBoxLayout(dialog)
            intro = QLabel(f"{tank['credits']} credits available · Purchasing one round uses your turn.")
            intro.setWordWrap(True); body.addWidget(intro)
            shop_scroll=QScrollArea();shop_scroll.setWidgetResizable(True)
            shop=QWidget();cards=QVBoxLayout(shop)
            for item in view["weapons"]:
                stock=tank["ammo"][item["id"]]
                row=QFrame();row.setObjectName("card");content=QVBoxLayout(row)
                title=QLabel(item["name"]+"  ·  "+("Unlimited" if item["id"]==0 else f"{stock} rounds"));title.setObjectName("cardTitle");content.addWidget(title)
                details=QLabel(f"{item['tag'].capitalize()} · damage {item['damage']} · radius {item['radius']:g} · speed {item['speed']:g}")
                details.setWordWrap(True);details.setObjectName("muted");content.addWidget(details)
                if item["id"]:
                    buy=QPushButton(f"Buy one round · {item['cost']} credits");buy.setObjectName(f"scorchedBuy{item['id']}")
                    buy.setEnabled(can_play and tank["credits"]>=item["cost"] and stock<254)
                    def purchase(_=False,i=item["id"]):
                        if self.selected_id!=session["id"] or not self.engine:return
                        live=self.engine.session(session["id"])
                        if live["revision"]!=session["revision"] or live["current_player"]!=actor:return
                        dialog.accept();self._submit_action(bytes((view["actions"]["buy"],i)))
                    buy.clicked.connect(purchase);content.addWidget(buy)
                cards.addWidget(row)
            cards.addStretch(1);shop_scroll.setWidget(shop);body.addWidget(shop_scroll,1)
            close=QPushButton("Close");close.clicked.connect(dialog.reject);body.addWidget(close);dialog.exec()
        armory.clicked.connect(open_armory);box.insertWidget(box.indexOf(weapon),armory)
        box.addStretch(1)
        scroll.setWidget(controls); layout.addWidget(scroll, 2)
        self.board_layout.addWidget(host)
        self._fit_scorched_layout()
        saved_center=camera["center"]
        def initial_camera():
            if saved_center:
                # Retain user-selected camera without altering the follow setting.
                x,y=saved_center
                map_scroll.horizontalScrollBar().setValue(round(x*battlefield.width()-map_scroll.viewport().width()/2))
                map_scroll.verticalScrollBar().setValue(round(y*battlefield.height()-map_scroll.viewport().height()/2))
            elif own_tank:
                map_scroll.horizontalScrollBar().setValue(round(own_tank["x"]*camera["scale"]-map_scroll.viewport().width()/2))
                map_scroll.verticalScrollBar().setValue(round((view["sky_height"]-own_tank["world_y"])*camera["scale"]-map_scroll.viewport().height()*.65))
            save_camera()
            map_scroll.horizontalScrollBar().valueChanged.connect(save_camera)
            map_scroll.verticalScrollBar().valueChanged.connect(save_camera)
        QTimer.singleShot(0,map_scroll,initial_camera)
        preview()

    def _refresh_chat(self, sid: str | None):
        if not self.engine or not sid or sid != self.selected_id:
            return
        self.chat_list.clear()
        try: history = self.engine.chat_history(sid)
        except Exception: return
        for message in history:
            item = QListWidgetItem(f"{message['sender']}  ·  {message['delivery']}\n{message['body']}")
            item.setToolTip(message['body'])
            self.chat_list.addItem(item)
            mine = message['sender'] == self.settings.callsign
            row = QWidget(); row_layout = QHBoxLayout(row); row_layout.setContentsMargins(2, 4, 2, 4)
            bubble = QLabel(f"{message['sender']} · {message['delivery']}\n{message['body']}")
            bubble.setTextFormat(Qt.TextFormat.PlainText); bubble.setWordWrap(True)
            bubble.setTextInteractionFlags(Qt.TextInteractionFlag.TextSelectableByMouse)
            if mine:
                bubble.setStyleSheet("padding:10px 14px; border-radius:14px; color:#ffffff; background: qlineargradient(x1:0, y1:0, x2:1, y2:1, stop:0 #0f766e, stop:1 #042f2e); border: 1px solid #14b8a6; font-size:12px;")
            else:
                bubble.setStyleSheet("padding:10px 14px; border-radius:14px; color:#f1f5f9; background: qlineargradient(x1:0, y1:0, x2:1, y2:1, stop:0 #1e293b, stop:1 #0f172a); border: 1px solid #334155; font-size:12px;")
            natural_width = max(bubble.fontMetrics().horizontalAdvance(line) for line in bubble.text().splitlines()) + 24
            bubble.setProperty("natural_width", natural_width)
            if mine: row_layout.addStretch(1)
            row_layout.addWidget(bubble)
            if not mine: row_layout.addStretch(1)
            self.chat_list.setItemWidget(item, row)
        self._size_chat_rows()
        self.chat_list.scrollToBottom()

    def _size_chat_rows(self):
        # The list item's style adds 10 px on each side; leave room for the
        # row layout margins too, so the bubble never spills into its neighbor.
        available = max(1, self.chat_list.viewport().width() - 28)
        for index in range(self.chat_list.count()):
            item = self.chat_list.item(index)
            row = self.chat_list.itemWidget(item)
            if row is None:
                continue
            bubble = row.findChild(QLabel)
            width = min(available, max(130, bubble.property("natural_width")))
            bubble.setFixedWidth(width)
            height = bubble.heightForWidth(width)
            bubble.setFixedHeight(height)
            # QSS item padding/margin takes 22 px before the row is laid out.
            item.setSizeHint(QSize(available, height + 30))

    def _run(self, fn: Callable, on_done: Callable | None = None, on_error: Callable | None = None):
        task = Task(fn)
        self._tasks.add(task)
        action_sid = self.selected_id
        def done(value):
            self._tasks.discard(task)
            if action_sid and not on_error:
                self._action_errors.pop(action_sid, None)
            if on_done: on_done(value)
            self._refresh_sessions()
        task.signals.done.connect(done)
        def failed(err):
            self._tasks.discard(task)
            self.footer_label.setText(err)
            if on_error:
                on_error(err)
            elif self.layout_stack.currentWidget() is self.compact_tabs:
                QMessageBox.warning(self, "Action failed", err)
            elif self.selected_id and self.engine:
                self._action_errors[self.selected_id] = f"Action not accepted · {err}"
                try: self._refresh_table_feedback(self.engine.session(self.selected_id))
                except KeyError: pass
        task.signals.failed.connect(failed)
        self._pool.start(task)

    def _new_game(self):
        if not self.engine:
            QMessageBox.information(self, "Station unavailable", "Connect in Settings, or choose Play offline instead from the game library.")
            return
        game = self.game_choice.currentData(); peer = self.peer_input.text().strip().upper() or None
        hosted = self.hosted_checkbox.isChecked() and self.settings.transport == "broadcast"
        self._create_table(game, None if hosted else peer, hosted)

    def _create_table(self, game, peer, hosted, options=None):
        if not self.engine or game is None or self.settings.observer_mode or self._creating_table:
            return
        if self.settings.transport != "practice" and not self.settings.tx_enabled:
            return
        if game == "poker" and options is None:
            # The compact create button and practice library share the same
            # table-creation choices as the full radio invitation dialog.
            variant_dialog=QDialog(self)
            variant_dialog.setWindowTitle("New Poker table · variant and match length")
            controls=QVBoxLayout(variant_dialog)
            controls.addWidget(QLabel("Variant"))
            variant=QComboBox()
            for label,key in (("Five-card Draw","draw"),("Texas Hold'em","holdem"),("Omaha","omaha")):
                variant.addItem(label,key)
            controls.addWidget(variant)
            controls.addWidget(QLabel("Match length"))
            length=QComboBox()
            for label,count in (("5 hands",5),("10 hands",10),
                                ("Unlimited",0),("Quick single hand · Draw only",1)):
                length.addItem(label,count)
            controls.addWidget(length)
            def update():
                quick=length.findData(1)
                length.model().item(quick).setEnabled(variant.currentData()=="draw")
                if length.currentData()==1 and variant.currentData()!="draw":
                    length.setCurrentIndex(0)
            variant.currentIndexChanged.connect(update)
            buttons=QHBoxLayout()
            ok=QPushButton("Create table");ok.clicked.connect(variant_dialog.accept)
            cancel=QPushButton("Cancel");cancel.clicked.connect(variant_dialog.reject)
            buttons.addWidget(cancel);buttons.addWidget(ok);controls.addLayout(buttons)
            if variant_dialog.exec()!=QDialog.DialogCode.Accepted:return
            options={"variant":variant.currentData(),"hands":length.currentData()}
        self._creating_table = True
        self.library_button.setEnabled(False)
        def created(sid):
            self._creating_table = False
            self.library_button.setEnabled(True)
            self._created_game(sid)
        def failed(error):
            self._creating_table = False
            self.library_button.setEnabled(True)
            QMessageBox.warning(self, "Couldn't create table", error)
        self._run(partial(self.engine.create_game, game, peer, hosted=hosted, options=options), created, failed)

    def _join_game(self):
        if self.engine and self.selected_id: self._run(partial(self.engine.join_game, self.selected_id))

    def _announce_game(self):
        if self.engine and self.selected_id: self._run(partial(self.engine.announce_game, self.selected_id))

    def _spot_game(self):
        if not self.engine or not self.selected_id: return
        if not self.settings.dx_cluster_url:
            QMessageBox.information(self, "DX Cluster", "Configure a DX Cluster URL in Settings first."); return
        try:
            session = self.engine.session(self.selected_id)
            build_spot(session, self.settings.callsign, "14070", "Data2G USB")
        except (KeyError, ValueError) as exc:
            QMessageBox.warning(self, "DX Cluster", str(exc)); return
        dialog = QDialog(self)
        dialog.setWindowTitle("Spot my game · DX Cluster")
        layout = QVBoxLayout(dialog)
        form = QFormLayout()
        frequency = QLineEdit(); frequency.setPlaceholderText("14070")
        mode = QLineEdit("Data2G USB")
        note = QLineEdit("Open game · stations welcome")
        form.addRow("Dial frequency (kHz)", frequency)
        form.addRow("Mode / transport", mode)
        form.addRow("Message", note)
        layout.addLayout(form)
        publish = QPushButton("Publish spot"); publish.clicked.connect(dialog.accept)
        layout.addWidget(publish)
        if dialog.exec() != QDialog.DialogCode.Accepted: return
        try:
            payload = build_spot(session, self.settings.callsign, frequency.text(), mode.text(), note.text())
        except ValueError as exc:
            QMessageBox.warning(self, "DX Cluster", str(exc)); return
        self._run(partial(post_spot, self.settings.dx_cluster_url, payload),
                  lambda _: self.footer_label.setText("Game spotted on the DX Cluster"))

    def _set_reply_order(self):
        if self.engine and self.selected_id:
            self._run(partial(self.engine.set_reply_order, self.selected_id, self.order_input.text()))

    def _retry_move(self):
        if self.engine and self.selected_id: self._run(partial(self.engine.resend_pending_action, self.selected_id))

    def _created_game(self, sid: str):
        self._preserve_empty_selection = False
        self.selected_id = sid
        if self.settings.transport != "practice":
            self.focus_toggle.setChecked(False)
        if self.layout_stack.currentWidget() is self.compact_tabs:
            self.compact_tabs.setCurrentIndex(1)

    def _invite_player(self):
        if not self.engine or not self.selected_id: return
        game = self.engine.registry.by_id(self.engine.session(self.selected_id)["game_id"])
        if not self.settings.can_offer_game(game.key):
            self.footer_label.setText(f"Enable Experimental games in settings to invite players to {game.name}.")
            return
        peer = self.peer_input.text().strip().upper()
        if not peer:
            self.footer_label.setText("Enter a callsign to invite to this lobby."); return
        sid = self.selected_id
        self._run(partial(self.engine.invite_player, sid, peer))

    def _start_game(self):
        if self.engine and self.selected_id:
            sid = self.selected_id; self._run(partial(self.engine.start_game, sid))

    def _cancel_invitation(self):
        if not self.engine or not self.selected_id: return
        peer = self.peer_input.text().strip().upper()
        if not peer:
            self.footer_label.setText("Enter the pending station callsign to cancel its invitation."); return
        sid = self.selected_id
        self._run(partial(self.engine.cancel_invitation, sid, peer))

    def _accept_invite(self):
        if self.engine and self.selected_id:
            sid = self.selected_id; self._run(partial(self.engine.accept_invite, sid))

    def _render_world_conquest(self, session, view):
        """Native Qt strategy map with exact synchronized rules and local drafts."""
        sid = session["id"]
        revision = session["revision"]
        previous = getattr(self, "_world_plan", None)
        if previous is None or previous["key"] != (sid, revision):
            self._world_plan = {"key": (sid, revision), "selected": None, "source": None,
                                "target": None, "alloc": {}}
        plan = self._world_plan
        palette = ("#138d79", "#e4a347", "#a58af5", "#e06a72", "#55a8e1", "#d5bd70", "#526478")
        permitted = (session["status"] == "active" and
                     not self.settings.observer_mode and not session.get("pending_action")
                     and not session.get("resync_pending") and
                     session["current_player"] == self.settings.callsign and
                     (self.settings.transport == "practice" or self.settings.tx_enabled))
        regions = view["regions"]
        host=QFrame();host.setObjectName("worldPanel")
        host.setStyleSheet("""
            QFrame#worldPanel{background:#101f2e;border:2px solid #957242;border-radius:14px}
            QLabel#worldTitle{color:#ffe2a1;font-size:18px;font-weight:900}
            QLabel#worldSubtitle{color:#b5dacd;font-size:12px}
            QLabel#worldLegend{color:#bed2d5;font-size:11px}
            QLabel#worldInfo{color:#f0e8cf;font-size:11px}
            QFrame#worldCommandDesk{background:#182f3e;border:1px solid #567574;border-radius:9px}
            QPushButton#worldCommand{background:#274658;color:#f7f0dc;border:1px solid #537a88;
                border-radius:7px;padding:7px;font-weight:800}
            QPushButton#worldPrimary{background:#f1cc79;color:#19362f;border:1px solid #ffedb8;
                border-radius:7px;padding:7px;font-weight:900}
            QPushButton:disabled{background:#26323b;color:#72838d;border-color:#465462}
        """)
        vertical=QVBoxLayout(host);vertical.setContentsMargins(12,10,12,10);vertical.setSpacing(8)
        title=QLabel("♟  WORLD CONQUEST    •    ROUND %d" % view["round"])
        title.setObjectName("worldTitle");title.setWordWrap(True);vertical.addWidget(title)
        subtitle=QLabel("✦  %s   ·   %s" % (view["phase"].upper(),view["turn"]))
        subtitle.setObjectName("worldSubtitle");vertical.addWidget(subtitle)
        # Keep the command desk *before* the map so narrow screens still show
        # all actions without needing to scroll beyond a large strategy map.
        actions=QFrame();actions.setObjectName("worldCommandDesk")
        action_box=QGridLayout(actions)
        action_box.setContentsMargins(8,8,8,8);action_box.setSpacing(6)
        vertical.addWidget(actions)
        legend=QLabel("   •   ".join("%s: %d regions · %d armies" %
                       (score["name"],score["regions"],score["armies"])
                       for score in view["scores"]))
        legend.setObjectName("worldLegend");legend.setWordWrap(True)
        scene=QGraphicsScene(host)
        scene.setSceneRect(0,0,900,355)
        def project(point):
            lon,lat=point
            return QPointF((lon+180)*2.5,(86-lat)*2.4)

        def choose(region_id):
            if plan["selected"] == region_id:
                plan["selected"] = None
                if plan["source"] == region_id:
                    plan["source"] = None
                    plan["target"] = None
                elif plan["target"] == region_id:
                    plan["target"] = None
                redraw()
                return
            plan["selected"] = region_id
            r = regions[region_id]; seat = view["turn_seat"]
            if permitted:
                if view["phase"]=="attack":
                    if r["owner"] == seat and r["armies"]>1:
                        plan["source"]=region_id; plan["target"]=None
                    elif (plan["source"] is not None and
                          region_id in regions[plan["source"]]["neighbors"] and r["owner"]!=seat):
                        plan["target"]=region_id
                elif view["phase"]=="fortify" and r["owner"]==seat:
                    if plan["source"] is None or regions[plan["source"]]["armies"]<2:
                        plan["source"]=region_id;plan["target"]=None
                    elif plan["source"] != region_id:
                        plan["target"]=region_id
            redraw()

        class WorldMapView(QGraphicsView):
            def resizeEvent(self,event):
                super().resizeEvent(event)
                self.fitInView(self.scene().sceneRect(),Qt.AspectRatioMode.KeepAspectRatio)
                self.scale(getattr(self,"_world_zoom",1),getattr(self,"_world_zoom",1))

            def zoom_map(self,factor):
                previous=getattr(self,"_world_zoom",1)
                current=max(1,min(5,previous*factor))
                if abs(current-previous)<.01:
                    return
                self._world_zoom=current
                self.setTransformationAnchor(QGraphicsView.ViewportAnchor.AnchorUnderMouse)
                self.scale(current/previous,current/previous)

            def wheelEvent(self,event):
                if event.angleDelta().y():
                    self.zoom_map(1.25 if event.angleDelta().y()>0 else .8)
                    event.accept()
                else:
                    super().wheelEvent(event)

            def mousePressEvent(self,event):
                if event.button()==Qt.MouseButton.MiddleButton:
                    self._world_pan=event.position().toPoint()
                    event.accept()
                    return
                item=self.itemAt(event.pos())
                if item is not None and item.data(0) is not None:
                    choose(int(item.data(0)))
                    return
                super().mousePressEvent(event)

            def mouseMoveEvent(self,event):
                origin=getattr(self,"_world_pan",None)
                if origin is not None:
                    current=event.position().toPoint()
                    dx=current.x()-origin.x();dy=current.y()-origin.y()
                    self.horizontalScrollBar().setValue(self.horizontalScrollBar().value()-dx)
                    self.verticalScrollBar().setValue(self.verticalScrollBar().value()-dy)
                    self._world_pan=current
                    event.accept()
                else:
                    super().mouseMoveEvent(event)

            def mouseReleaseEvent(self,event):
                if event.button()==Qt.MouseButton.MiddleButton:
                    self._world_pan=None
                    event.accept()
                else:
                    super().mouseReleaseEvent(event)

        map_view=WorldMapView(scene);map_view.setObjectName("worldMapView")
        map_view.setToolTip("Scroll to zoom  ·  middle-drag to pan  ·  click to select")
        map_view.setRenderHint(QPainter.RenderHint.Antialiasing)
        map_view.setHorizontalScrollBarPolicy(Qt.ScrollBarPolicy.ScrollBarAlwaysOff)
        map_view.setVerticalScrollBarPolicy(Qt.ScrollBarPolicy.ScrollBarAlwaysOff)
        viewport_width=max(300,self.board_scroll.viewport().width()-40)
        map_view.setFixedHeight(max(165,min(345,int(viewport_width*355/900)+22)))
        map_view.setStyleSheet("background:#0c293e;border:1px solid #42677b;border-radius:9px")
        vertical.addWidget(map_view);vertical.addWidget(legend)
        info=QLabel();info.setObjectName("worldInfo");info.setWordWrap(True);vertical.addWidget(info)
        action_columns=2 if viewport_width<620 else 3

        def place(widget):
            index=action_box.count()
            action_box.addWidget(widget,index//action_columns,index%action_columns)
            return widget

        def make_button(text,callback,allowed=True,primary=False):
            b=QPushButton(text)
            b.setObjectName("worldPrimary" if primary else "worldCommand")
            b.setEnabled(permitted and allowed);b.setMinimumHeight(35)
            b.clicked.connect(lambda checked=False:callback())
            return place(b)

        def spend():
            return sum(plan["alloc"].values())

        def add_reinforcement(index,amount):
            if index is None or not 0<=index<42 or regions[index]["owner"]!=view["turn_seat"]:
                return
            if amount>0 and spend()+amount>view["remaining"]:
                return
            plan["alloc"][index]=max(0,plan["alloc"].get(index,0)+amount)
            if not plan["alloc"][index]: del plan["alloc"][index]
            redraw()

        def valid_border():
            a,b=plan["source"],plan["target"]
            return (a is not None and b is not None and b in regions[a]["neighbors"]
                    and regions[a]["owner"]==view["turn_seat"]
                    and regions[b]["owner"]!=view["turn_seat"] and regions[a]["armies"]>1)

        def redraw():
            scene.clear()
            for lat in (-30,0,30,60):
                yy=project((0,lat)).y()
                scene.addLine(0,yy,900,yy,QPen(QColor("#254658"),1,Qt.PenStyle.DotLine))
            for r in regions:
                selected=r["id"] in (plan["selected"],plan["source"],plan["target"])
                adjacent=(plan["source"] is not None and
                          r["id"] in regions[plan["source"]]["neighbors"])
                changed=r["id"] in (session.get("last_action_cue") or {}).get("indices",[])
                stroke=QPen(QColor("#ffe29b" if changed else "#fbe9bd" if selected else
                                   "#8ce0e5" if adjacent else "#102b40"),
                            3.5 if changed else 2.3 if selected else 1.65 if adjacent else 1.2)
                for ring in r.get("polygons",[r["polygon"]]):
                    points=QPolygonF([project(point) for point in ring])
                    item=scene.addPolygon(points,stroke,QBrush(QColor(palette[r["owner"]])))
                    item.setData(0,r["id"])
                    item.setToolTip("%s · %d armies" %(r["name"],r["armies"]))
            for r in regions:
                pt=project((r["lon"],r["lat"]))
                selected=r["id"] in (plan["selected"],plan["source"],plan["target"])
                dot=scene.addEllipse(pt.x()-11,pt.y()-11,22,22,
                                     QPen(QColor("#fff" if selected else palette[r["owner"]]),2),
                                     QBrush(QColor("#121d2b")))
                dot.setData(0,r["id"]);dot.setToolTip("%s · %d armies"%(r["name"],r["armies"]))
                label=scene.addText(str(r["armies"]))
                label.setDefaultTextColor(QColor("#f4f6fa"))
                label.setPos(pt.x()-label.boundingRect().width()/2,pt.y()-label.boundingRect().height()/2)
                label.setData(0,r["id"])
            region = regions[plan["selected"]] if plan["selected"] is not None else None
            if region:
                who="Neutral" if region["owner"]==6 else view["scores"][region["owner"]]["name"]
                info.setText("%s  •  %s  •  %d armies  •  Neighbors: %s" %
                             (region["name"],who,region["armies"],
                              ", ".join(regions[i]["name"] for i in region["neighbors"])))
            else:
                info.setText("Select a territory · scroll to zoom · middle-drag to pan. %s is playing."%view["turn"])
            while action_box.count():
                child=action_box.takeAt(0)
                if child.widget(): child.widget().deleteLater()
            phase=view["phase"]
            if phase=="reinforce":
                if view.get("rules")=="classic":
                    held=view.get("hand_cards",[])
                    if held:
                        label=QLabel("RISK CARDS · "+", ".join(
                            str(c+1) if c<42 else "Wild" for c in held))
                        label.setObjectName("worldSubtitle");label.setWordWrap(True);place(label)
                    if view.get("card_sets"):
                        cards=view["card_sets"][0]
                        make_button("♣ TRADE SET 📡",lambda c=cards:self._submit_action(bytes((0x13,*c))),primary=True)
                    elif len(held)>=5:
                        label=QLabel("Five cards: trade a set to place armies")
                        label.setObjectName("worldSubtitle");place(label)
                rid=plan["selected"]
                friendly=rid is not None and regions[rid]["owner"]==view["turn_seat"]
                def commit():
                    pairs=sorted(plan["alloc"].items())
                    data=(bytes((0x10,pairs[0][0])) if pairs[0][1]==view["remaining"]
                          else bytes((0x12,pairs[0][0],pairs[0][1]))) if len(pairs)==1 else bytes(
                              (0x11,)+tuple(v for pair in pairs for v in pair))
                    self._submit_action(data)
                partial=(view.get("step_actions") and len(plan["alloc"])==1
                         and 0<spend()<view["remaining"])
                make_button("📡 PLACE NOW" if partial else "↗ COMMIT ARMIES 📡",
                            commit,spend()>0 and (partial or spend()==view["remaining"]),primary=True)
                make_button("＋ ALL REMAINING",lambda:add_reinforcement(rid,view["remaining"]-spend()),
                            friendly and spend()<view["remaining"])
                make_button("＋ 1 ARMY",lambda:add_reinforcement(rid,1),friendly and spend()<view["remaining"])
                make_button("− 1 ARMY",lambda:add_reinforcement(rid,-1),friendly and plan["alloc"].get(rid,0)>0)
                make_button("CLEAR DRAFT",lambda:(plan["alloc"].clear(),redraw()),spend()>0)
                label=QLabel("Placed %d / %d" %(spend(),view["remaining"]))
                label.setObjectName("worldSubtitle");place(label)
            elif phase=="attack":
                src,dst=plan["source"],plan["target"]
                status=("%s → %s" %(regions[src]["name"],regions[dst]["name"])
                        if src is not None and dst is not None
                        else "Pick a friendly source, then enemy neighbor")
                dice=QSpinBox()
                max_dice=(min(3,regions[src]["armies"]-1) if src is not None and
                          view.get("rules")=="classic" else 3)
                dice.setRange(1,max(1,max_dice));dice.setValue(max(1,max_dice))
                make_button("⚄ ROLL ONCE 📡" if view.get("step_actions") else "⚔ ATTACK 📡",
                            lambda:self._submit_action(bytes(
                                (0x21 if view.get("step_actions") else 0x20,src,dst,dice.value(),0))),
                            valid_border(),primary=True)
                if view.get("step_actions"):
                    make_button("⚔ FIGHT TO FINISH 📡",lambda:self._submit_action(
                        bytes((0x20,src,dst,dice.value(),0))),valid_border())
                make_button("END ATTACKS ↗",lambda:self._submit_action(bytes((0x30,))))
                place(dice)
                status_label=QLabel(status);status_label.setWordWrap(True)
                status_label.setObjectName("worldSubtitle");place(status_label)
            elif phase=="fortify":
                src,dst=plan["source"],plan["target"]
                qty=QSpinBox()
                qty.setRange(1,min(255,regions[src]["armies"]-1)
                             if src is not None and regions[src]["armies"]>1 else 1)
                valid=src is not None and dst is not None and src!=dst and (
                    regions[src]["owner"]==view["turn_seat"]==regions[dst]["owner"]) and (
                    view.get("rules")!="classic" or dst in regions[src]["neighbors"])
                make_button("♟ FORTIFY ↗",lambda:self._submit_action(
                    bytes((0x40,src,dst,qty.value()))),valid,primary=True)
                make_button("END TURN ↗",lambda:self._submit_action(bytes((0x41,))))
                place(qty)
                label=QLabel("Pick friendly source → destination")
                label.setObjectName("worldSubtitle");label.setWordWrap(True);place(label)
            else:
                place(QLabel("Winner: "+str(view["winner"])))
        redraw()
        self.board_layout.addWidget(host)

    def _submit_action(self, action: bytes):
        if self.engine and self.selected_id:
            session = self.engine.session(self.selected_id)
            if session.get("sync_requested_at", 0) > session.get("sync_at", 0) or any(word in (session.get("error") or "").lower() for word in ("missed moves", "state conflict", "awaiting snapshot", "delivery unconfirmed")):
                self.footer_label.setText("Resync this table before sending your move.")
                return
            sid = self.selected_id
            if sid in self._move_jobs or session.get("pending_action") is not None:
                return
            self._action_errors.pop(sid, None)
            self._move_jobs.add(sid); self._refresh_table_feedback(session)
            def done(_):
                self._move_jobs.discard(sid)
            def failed(error):
                self._move_jobs.discard(sid)
                self._action_errors[sid] = f"Move not accepted · {error}"
                if self.engine and self.selected_id == sid:
                    try:
                        current = self.engine.session(sid)
                        if current.get("view", {}).get("kind") == "scorched-earth":
                            self._board_signature = None
                            self._last_scorched_animation_key = (sid,current["revision"])
                            self._scorched_started = 0
                            self._show_session(sid)
                        self._refresh_table_feedback(current)
                    except KeyError: pass
            self._run(partial(self.engine.legal_action, sid, action), done, failed)

    def _submit_hex_action(self, text: str):
        try: action = bytes.fromhex(text.strip())
        except ValueError:
            self.footer_label.setText("Enter a valid hexadecimal game action."); return
        self._submit_action(action)

    def _word_state(self, session: dict):
        game = self.engine.registry.by_id(session["game_id"])
        state = game.decode_state(session["state"])
        game.validate_roster(state, tuple(session["players"]))
        return state

    def _submit_word_placement(self, session: dict, start: str, direction: str, word: str):
        try:
            if not self.engine or self.selected_id != session["id"]:
                return
            live = self.engine.session(session["id"])
            if live["revision"] != session["revision"] or live["current_player"] != self.settings.callsign:
                raise ValueError("Table changed; refresh your draft")
            action = make_placement(self._word_state(live), self.settings.callsign, start, direction, word)
            self._submit_action(action)
        except Exception as exc:
            self.footer_label.setText(str(exc))

    def _submit_word_exchange(self, session: dict, tiles: str):
        try:
            action = make_exchange(self._word_state(session), session["current_player"], tiles)
            self._submit_action(action)
        except Exception as exc:
            self.footer_label.setText(str(exc))

    def _send_chat(self):
        text = self.chat_input.text().strip()
        if not self.engine or not self.selected_id or not text: return
        sid = self.selected_id
        def sent(_seq):
            if self.selected_id == sid and self.chat_input.text().strip() == text:
                self.chat_input.clear()
            self._refresh_chat(sid)
        self._run(partial(self.engine.send_chat, sid, text), sent)

    def _connect_peer(self):
        if not self.engine: return
        peer = self.peer_input.text().strip().upper()
        if not peer:
            self.footer_label.setText("Enter a callsign to connect or resume."); return
        self._run(partial(self.engine.connect_peer, peer))

    def _disconnect_peer(self):
        if self.engine: self._run(self.engine.disconnect)

    def _sync_selected(self):
        if self.engine and self.selected_id:
            if self.settings.observer_mode and QMessageBox.question(self, "Transmit snapshot request",
                    "This will transmit one synchronization request over the radio. Continue?") != QMessageBox.StandardButton.Yes:
                return
            sid = self.selected_id; self._run(partial(self.engine.request_sync, sid))

    def _show_gearshift(self):
        if self._embedded_engine is not None or self.settings.transport!='broadcast':
            return
        from .gearshift_ui import GearshiftDialog
        from .gearbox import parse_modes, default_modes
        from pathlib import Path
        dialog=getattr(self,'_gearshift_dialog',None)
        if dialog is not None and dialog.isVisible():
            dialog.raise_();dialog.activateWindow();return
        path=self._ui_settings.value('gearshift/thresholdFile','') or ''
        try: modes=default_modes()
        except (OSError,ValueError): modes={}
        if path:
            try:modes=parse_modes(path)
            except (OSError,ValueError):pass
        transport = self.engine.transport if self.engine else None
        live_modes = getattr(transport, 'gear_modes', {})
        online = transport is not None and not (hasattr(transport, 'closed') and transport.closed.is_set())
        if live_modes and online:
            modes = live_modes
        dialog=GearshiftDialog(self.settings.broadcast_mode,modes,self)
        dialog.source.setText('Mode source: connected Data2G host' if live_modes and online else
                              'Mode source: local file / bundled HF map (fallback)' if online else
                              'Offline · local mode map; connect Data2G to apply gears')
        self._gearshift_dialog=dialog
        if path and not modes:
            dialog.explanation.setText('Previously selected thresholds unavailable: '+
                str(Path(path).name)+' · Load an existing Data2G Submode Map.')
        def capture_load():
            filename,_=QFileDialog.getOpenFileName(dialog,'Open Data2G mode thresholds','','JSON (*.json)')
            if filename:
                try:
                    dialog.load_modes(filename)
                except (ValueError,OSError) as exc:
                    QMessageBox.warning(dialog,'Invalid mode thresholds',str(exc));return
                self._ui_settings.setValue('gearshift/thresholdFile',filename)
        dialog.load_file.clicked.disconnect()
        dialog.load_file.clicked.connect(capture_load)
        def change_mode(mode):
            if not self.engine or not hasattr(self.engine.transport,'set_broadcast_mode'):
                QMessageBox.information(dialog,'Connect Data2G',
                    'Connect to a Data2G broadcast station before shifting gear.')
                return
            dialog.apply.setEnabled(False)
            def accepted(result):
                # Only persist the choice when Data2G acknowledges it.
                self.settings.broadcast_mode=result
                self.settings.save()
                dialog.set_current_mode(result)
                dialog.apply.setEnabled(True)
                self.gearshift_button.setText('⚙ '+result)
            def failed(message):
                dialog.apply.setEnabled(True)
                QMessageBox.warning(dialog,'Gear shift rejected',message)
            self._run(lambda:self.engine.transport.set_broadcast_mode(mode),
                      on_done=accepted,on_error=failed)
        dialog.mode_selected.connect(change_mode)
        dialog.show()

    def _edit_settings(self):
        if self._embedded_engine is not None:
            QMessageBox.information(self, "Ragtime-managed radio",
                                    "Ragtime manages the station, modem and transmit controls. "
                                    "Change these in Ragtime Settings > Plugins or Radio.")
            return
        previous_mode = self.settings.transport
        dialog = SettingsDialog(self.settings, self)
        if dialog.exec() == QDialog.DialogCode.Accepted:
            if previous_mode != self.settings.transport:
                self.chat_toggle.setChecked(self.settings.transport != "practice")
                self.selected_id = None
                self._table_list_initialized = False
            self.connect_button.setVisible(self.settings.transport == "connected")
            self.disconnect_button.setVisible(self.settings.transport == "connected")
            if self.settings.transport != "broadcast":
                self.hosted_checkbox.setChecked(False)
            self._update_new_game_mode()
            self._update_cq_visibility()
            self._populate_games()
            self._apply_style()
            self.gearshift_button.setEnabled(self.settings.transport=='broadcast')
            self.gearshift_button.setText('⚙ '+(self.settings.broadcast_mode or 'Gear'))
            self.connect_service()

    def closeEvent(self, event):
        if self.unsubscribe:
            self.unsubscribe(); self.unsubscribe = None
        engine, self.engine = self.engine, None
        if engine and engine is not self._embedded_engine:
            engine.close()
        event.accept()


def main():
    parser = argparse.ArgumentParser(description="Radio Arcade desktop client")
    parser.add_argument("--callsign")
    parser.add_argument("--host")
    parser.add_argument("--transport", choices=("broadcast", "connected", "practice"))
    parser.add_argument("--observer", action="store_true", help="passively watch KISS broadcast games")
    args, qt_args = parser.parse_known_args()
    settings = Settings.load()
    if args.callsign: settings.callsign = args.callsign.upper()
    if args.host: settings.host = args.host
    if args.transport: settings.transport = args.transport
    if args.observer: settings.observer_mode = True
    app = QApplication([sys.argv[0], *qt_args]); app.setApplicationName("Radio Arcade")
    if not settings.callsign:
        if args.transport == "practice":
            settings.callsign = "PLAYER"
        else:
            welcome = OnboardingDialog()
            if welcome.exec() != QDialog.DialogCode.Accepted:
                return
            if welcome.mode == "practice":
                settings.transport = "practice"; settings.observer_mode = False
                settings.callsign = "PLAYER"
                settings.save()
            else:
                settings.transport = "broadcast" if welcome.mode == "observer" else args.transport or "broadcast"; settings.observer_mode = welcome.mode == "observer"
                settings.tx_enabled = welcome.mode != "observer"
                setup_window = ArcadeWindow(settings)
                dialog = SettingsDialog(settings, setup_window)
                if dialog.exec() != QDialog.DialogCode.Accepted:
                    setup_window.close()
                    return
                setup_window.close(); setup_window.deleteLater()
    window = ArcadeWindow(settings)
    window.show(); window.connect_service()
    sys.exit(app.exec())


if __name__ == "__main__":
    main()
