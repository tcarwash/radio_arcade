"""Standalone live game presentation sharing the engine with the native plugin."""
from html import escape
from PySide6.QtCore import QTimer,QUrl
from PySide6.QtGui import QDesktopServices
from PySide6.QtWidgets import (QDialog,QVBoxLayout,QHBoxLayout,QPushButton,QLabel,
    QTextBrowser,QInputDialog,QMessageBox,QWidget,QCheckBox)

def show_live_games(parent):
    e=parent.engine
    if not e:return
    existing=getattr(parent,"_live_dialog",None)
    if existing and existing.isVisible():
        existing.raise_();return
    d=QDialog(parent);parent._live_dialog=d
    # Qt's system palette may be light even in the dark Ragtime desktop.
    # Style the complete control window, not only the countdown and labels.
    d.setStyleSheet("""
        QDialog { background-color:#0d0d18; color:#f5f7ff; }
        QLabel { color:#f5f7ff; }
        QTextBrowser { background:#141424; color:#f5f7ff;
            border:1px solid #4e376f; border-radius:12px; padding:11px; }
        QPushButton { background:#1d1d32; color:#F1FBFF;
            border:1px solid #47748A; border-radius:9px;
            padding:9px 12px; font-weight:bold; }
        QPushButton:hover { border-color:#46E7B6; background:#352658; }
        QPushButton:disabled { color:#7795A6; background:#171725; border-color:#30304a; }
        QScrollBar:vertical { background:#141424; width:12px; }
        QScrollBar::handle:vertical { background:#65448d; border-radius:5px; }
        QProgressBar { background:#141424; border:1px solid #4e376f; border-radius:6px; }
    """)
    from .live_feed_hosts import ShowHosts,selected_stream_url
    follower=ShowHosts(e)
    d.setWindowTitle("Radio Arcade · Live Games");d.resize(900,720)
    root=QVBoxLayout(d)
    row=QHBoxLayout()
    heading=QLabel("RADIO ARCADE LIVE")
    heading.setStyleSheet("font-size:20px;font-weight:bold;color:#00f5ff")
    root.addWidget(heading)
    from .live_presentation import countdown, VoteMotion, AchievementFeed
    motion=VoteMotion()
    feed=AchievementFeed()
    clock_label=QLabel();clock_label.setStyleSheet("font-size:38px;font-weight:900;color:#ffcb66")
    root.addWidget(clock_label)
    notice_label=QLabel();notice_label.setStyleSheet("font-size:20px;font-weight:bold;color:#36c99a;background:#145345;padding:10px")
    notice_label.hide();root.addWidget(notice_label)
    from PySide6.QtWidgets import QProgressBar
    votes=[]
    for i in range(4):
        label=QLabel();label.setStyleSheet("font-size:16px;font-weight:bold")
        bar=QProgressBar();bar.setRange(0,1000);bar.setTextVisible(False);bar.setFixedHeight(14)
        root.addWidget(label);root.addWidget(bar);votes.append((label,bar))
        label.hide();bar.hide()
    view=QTextBrowser();view.setMaximumHeight(125);root.addWidget(view)
    def action(fn):
        try:fn()
        except (ValueError,OSError,RuntimeError) as ex:QMessageBox.warning(d,"Live Games",str(ex))
        refresh()
    def start():
        from .live_host_ui import LiveHostSetupDialog
        setup=LiveHostSetupDialog(d)
        if setup.exec()==QDialog.DialogCode.Accepted:
            values=setup.config()
            action(lambda:e.live_games.start(**values))
    def advance():
        from .live_games import GAMES
        game,ok=QInputDialog.getItem(d,"Next round","Game",list(GAMES),0,False)
        if not ok:return
        bands=e.live_games.snapshot()["bands"]
        band=None
        if bands:
            band,ok=QInputDialog.getItem(d,"Next round","Band",bands,0,False)
            if not ok:return
        action(lambda:e.live_games.next_round(game,band))
    from .live_player_panel import LivePlayerPanel
    from PySide6.QtWidgets import QScrollArea
    player=LivePlayerPanel(e,d)
    def station_settings():
        edit=getattr(parent,'_edit_settings',None)
        if callable(edit):edit()
        else:QMessageBox.information(d,'Station locator','Set your station locator in Settings, then return to Arcade Live.')
        if parent.engine is not e:d.close()
        else:player._ready()
    player.open_settings.connect(station_settings)
    player_scroll=QScrollArea(d)
    player_scroll.setObjectName('arcade-player-scroll')
    player_scroll.setWidgetResizable(True)
    player_scroll.setWidget(player)
    player_scroll.setMinimumHeight(240)
    player_scroll.setStyleSheet('QScrollArea, QScrollArea > QWidget > QWidget {border:0;background:#0d0d18}')
    follow_show=[False]
    # The first thing a player sees is the playable controller, not a popup.
    root.insertWidget(2,player_scroll,1)
    def submit(code_override=None):
        # Retain the public button name for existing workflows, but it only
        # loads a game into the panel. It does not transmit over RF.
        if code_override:
            follow_show[0]=True
            player.load(code_override)
            player.apply_cue(follower.current())
            refresh()
        else:
            follow_show[0]=False
            player.feed_blocked=False
            player.input.setFocus()
            if player.input.text().strip():player.load()
    def transmit(code,answer,remember):
        if follow_show[0]:
            import time
            from .live_round_codes import split_code
            cue=follower.current() if not follower.status() else None
            try:
                current=cue and (cue.get('extended_code') or cue.get('round_code'))
                matches=bool(current and split_code(current)[0]==split_code(code)[0])
            except ValueError:matches=False
            deadline=(cue or {}).get('deadline')
            if (not matches or not cue.get('active') or cue.get('state')=='revealed'
                    or isinstance(deadline,(int,float)) and deadline<=time.time()):
                player.feed_blocked=True
                player.status.setText('Round changed or closed · waiting for show')
                player._ready();return
        from .live_dx_profile import configured_grid
        def send():
            if answer in 'ABCD' and len(answer)==1:
                grid=configured_grid(e) if player.distance_capable else None
                if grid:e.submit_live_answer(code,answer,grid=grid)
                else:e.submit_live_answer(code,answer)
            else:
                e.submit_live_checkin(code,answer)
            player.sent()
        action(send)
    player.transmit.connect(transmit)
    host=QPushButton("Host event");host.clicked.connect(start);row.addWidget(host)
    send=QPushButton("Load game code");send.clicked.connect(lambda:submit());send.hide()
    join=QPushButton('Join current show');join.clicked.connect(lambda:submit(
        (follower.current().get('extended_code') or follower.current().get('round_code'))
        if follower and follower.current() and follower.current().get('active') else None))
    def open_sources():
        from .live_feed_settings_ui import configure_show_hosts
        configure_show_hosts(d,follower)
        follow_show[0]=False
        player.code=None;player.choice=None;player._ready()
        refresh()
    sources=QPushButton('Show sources…')
    sources.clicked.connect(open_sources)
    source_row=QHBoxLayout();source_row.addWidget(join,1);source_row.addWidget(sources)
    watch=QPushButton('▶ Watch Live')
    def open_stream():
        url=selected_stream_url(follower)
        if url and not QDesktopServices.openUrl(QUrl(url)):
            QMessageBox.information(d,'Watch Live','Open this stream in your browser:\n'+url)
    watch.clicked.connect(open_stream)
    source_row.addWidget(watch)
    root.insertLayout(1,source_row)
    reveal=QPushButton("Reveal");reveal.clicked.connect(lambda:action(e.live_games.reveal));row.addWidget(reveal)
    next_round=QPushButton("Next round");next_round.clicked.connect(advance);row.addWidget(next_round)
    end=QPushButton("End event");end.clicked.connect(lambda:action(e.live_games.end));row.addWidget(end)
    from .live_broadcast import show_broadcast
    screen=QPushButton("Broadcast View  ⛶")
    screen.setToolTip("Open 16:9 presentation; press F11 for fullscreen, Esc to close")
    screen.clicked.connect(lambda:show_broadcast(parent))
    row.addWidget(screen)
    host_controls=QWidget(d);host_controls.setLayout(row)
    root.addWidget(host_controls)
    host_toggle=QCheckBox("Host tools");root.addWidget(host_toggle)
    host_toggle.toggled.connect(lambda _:refresh())
    player.load_button.clicked.connect(lambda _:follow_show.__setitem__(0,False))
    player.input.returnPressed.connect(lambda:follow_show.__setitem__(0,False))
    def refresh():
        if parent.engine is not e:d.close();return
        data=e.live_games.snapshot();r=data["round"]
        player.update_live_status(data)
        label,value=countdown(data);clock_label.setText(label+"  "+value)
        hosting=bool(data["active"] or host_toggle.isChecked())
        host_controls.setVisible(hosting)
        view.setMaximumHeight(240 if hosting else 105)
        clock_label.setVisible(hosting)
        timing=data.get('timing') or {}
        from .live_presets import PRESETS
        pace=timing.get('preset')
        d.setWindowTitle('Radio Arcade · Live Games'+
            (' · '+PRESETS[pace].label if pace in PRESETS else ''))
        motion.update(data)
        notice=feed.update(data)
        notice_label.setVisible(bool(notice))
        if notice:
            notice_label.setText(notice["callsign"]+" · "+notice["title"].upper()+" — "+notice["detail"])
            notice_label.setStyleSheet(f"font-size:20px;font-weight:bold;color:#36c99a;background:#145345;padding:8px;border:{1+round(3*feed.emphasis())}px solid #36c99a;border-radius:6px")
        ballot=data.get("ballot");bars=motion.values()
        for i,(label_widget,bar) in enumerate(votes):
            visible=bool(ballot and i<len(ballot["counts"]))
            label_widget.setVisible(visible);bar.setVisible(visible)
            if visible:
                lead=i in ballot["leaders"] and not r["revealed"]
                winner=r["revealed"] and i in r.get("winners",[])
                label_widget.setText(chr(65+i)+". "+r["choices"][i]+f"   {ballot['counts'][i]} votes"+("  · LEADING" if lead else "")+("  · NEW VOTE" if motion.pulse(i) else ""))
                label_widget.setStyleSheet("font-size:16px;font-weight:bold;color:"+("#36c99a" if lead or winner else "#ffcb66" if motion.pulse(i) else "palette(text)"))
                bar.setStyleSheet("QProgressBar{background:#141424;border:1px solid #4e376f;border-radius:5px;}QProgressBar::chunk{background:"+("#36c99a" if lead or winner else "#ffcb66")+";border-radius:4px;}")
                bar.setValue(round(bars[i]*1000))
        host.setEnabled(not data["active"])
        send.setEnabled(True)
        status=getattr(follower,'status',None)
        error=status() if callable(status) else None
        remote=follower.current() if follower and not error else None
        player.feed_blocked=False
        if follow_show[0]:
            if remote and remote.get('active'):
                show_code=remote.get('extended_code') or remote.get('round_code')
                if show_code and show_code!=player.code:player.load(show_code)
                player.apply_cue(remote)
                import time
                deadline=remote.get('deadline')
                player.feed_blocked=(not show_code or remote.get('state')=='revealed' or
                    isinstance(deadline,(int,float)) and deadline<=time.time())
            else:player.feed_blocked=True
            if player.feed_blocked:
                player.status.setText('Round closed · waiting for next round' if remote else 'Show feed disconnected · load a manual code to play')
        player._ready()
        stream_url=selected_stream_url(follower)
        watch.setEnabled(bool(stream_url))
        watch.setToolTip(stream_url or "Selected host has not advertised a stream link")
        join.setVisible(follower.connected)
        join.setEnabled(bool(remote and remote.get('active') and send.isEnabled()))
        reveal.setEnabled(bool(data["active"] and r and not r["revealed"]));end.setEnabled(data["active"]);next_round.setEnabled(bool(data["active"] and data["mode"]=="manual" and r and r["revealed"]))
        out=["<p><b>"+escape(follower.label)+"</b> · "+(
            "Feed disconnected" if error else "On air" if remote and remote.get('active') else
            "Waiting for show" if follower.connected else "Manual / offline")+"</p>"]
        if remote and remote.get('active'):
            rx=(remote.get('receiver') or {}).get('name')
            _,clock=countdown({'transition_at':remote.get('deadline'),'phase':remote.get('phase')})
            out.append("<p>"+escape(str(remote.get('round_code') or ''))+" · "+escape(clock)+
                       (" · "+escape(str(rx)) if rx else "")+"</p>")
            previous=remote.get('previous_answer') or {}
            if previous.get('answer'):out.append("<p>Previous: "+escape(str(previous['answer']))+"</p>")
        if not hosting:
            html="".join(out)
            if getattr(d,"_last_html",None)!=html:view.setHtml(html);d._last_html=html
            return
        if timing:
            label=PRESETS[pace].label if pace in PRESETS else 'Custom'
            out.append('<p>PACE: '+escape(label)+f" · {timing['round_minutes']}m answers · "
                       f"{timing['vote_minutes']}m votes · {timing['reveal_seconds']}s reveal</p>")
        if r:
            import time
            seconds=max(0,int(r["deadline"]-time.time()))
            out.append(f'<h2>Round {r["code"]} · '+("REVEALED" if r["revealed"] else f"{seconds//60:02d}:{seconds%60:02d} remaining")+'</h2>')
            out.append("<h2>"+escape(r["question"])+"</h2>")
            for i,c in enumerate(r["choices"] if not ballot else []):
                correct=r["revealed"] and i in r.get("winners",[])
                if r["revealed"]:c += " · "+str(r["counts"][i])+(" votes" if r["voting"] else " answers")
                out.append(f'<p style="font-size:17px;color:{"#36c99a" if correct else "inherit"}">{chr(65+i)}. {escape(c)}{" ✓" if correct else ""}</p>')
            out.append(f'<h3>Submissions ({len(r["entries"])})</h3>')
            for x in r["entries"]:
                out.append("<p>"+escape(x["callsign"])+(" — voted" if r["revealed"] and r["voting"] else " — ✓ +100" if x.get("correct") else " — incorrect" if r["revealed"] else " — received")+"</p>")
        for key,label in (("game","Event leaderboard"),("all_time","All-time leaderboard")):
            out.append("<h3>"+label+"</h3>")
            for x in data[key]:out.append(f'<p>{escape(x["callsign"])} — {x["points"]}</p>')
        html="".join(out)
        if getattr(d,"_last_html",None)!=html:
            scroll=view.verticalScrollBar().value();view.setHtml(html);view.verticalScrollBar().setValue(scroll);d._last_html=html
        timer.setInterval(100 if motion.animating() or notice else 1000)
    timer=QTimer(d);timer.timeout.connect(refresh);timer.start(1000)
    d.finished.connect(lambda _:timer.stop())
    if follower:d.finished.connect(lambda _:follower.close())
    refresh();d.show()
