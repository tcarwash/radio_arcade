"""Optional DX-cluster world scoreboard extension (WSGI and SQLite).

Mount behind an existing DX Cluster origin with routes:
 POST /api/arcade/scores        submit station's locally known bests
 GET  /api/arcade/leaderboard  world community-reported high scores
 GET  /arcade/scoreboard       responsive public scoreboard

This is a standalone, mountable WSGI *component* for the existing DX Cluster,
not a new RF service or a trustworthy competition authority. Reports are
explicitly unverified. No radio transmissions or home telemetry are needed.
"""
from __future__ import annotations

from html import escape
import json
from pathlib import Path
import sqlite3
import threading
import time
from urllib.parse import parse_qs

MAX_REPORT = 128
MAX_BODY = 32768


def _call(raw):
    from .service import station_name
    if not isinstance(raw,str) or raw!=raw.strip().upper():
        raise ValueError("callsign must be uppercase")
    return station_name(raw)


def validate_report(data):
    if not isinstance(data,dict) or data.get("format")!=1 or data.get("scoring_version")!=2:
        raise ValueError("unsupported score report format")
    reporter=_call(data.get("reporter"))
    raw=data.get("scores")
    if not isinstance(raw,list) or len(raw)>MAX_REPORT:
        raise ValueError("score report must contain at most 128 entries")
    scores=[]
    seen=set()
    for entry in raw:
        if not isinstance(entry,dict):
            raise ValueError("invalid score entry")
        player=_call(entry.get("player"))
        game_id=entry.get("game_id")
        score=entry.get("score")
        source=entry.get("source")
        if (type(game_id) is not int or not 1<=game_id<=255 or
            type(score) is not int or not 0<=score<=1000 or
            source not in ("witnessed","gossip")):
            raise ValueError("invalid game score or source")
        if player==reporter and source!="witnessed":
            raise ValueError("reporter cannot claim another station's score as own witnessed")
        if (player,game_id) in seen:
            raise ValueError("duplicate score in report")
        seen.add((player,game_id))
        sfi=entry.get("sfi")
        kp=entry.get("kp")
        if sfi is not None and (type(sfi) is not int or not 0<=sfi<=511):
            raise ValueError("invalid sfi")
        if kp is not None and (type(kp) is not int or not 0<=kp<=9):
            raise ValueError("invalid kp")
        scores.append((reporter,player,game_id,score,source,sfi,kp))
    return reporter,scores


class WorldScoreboard:
    """Server-side cluster integration: per-reporter monotonic best claims."""
    def __init__(self,path):
        self.path=Path(path)
        self.path.parent.mkdir(parents=True,exist_ok=True)
        self._lock=threading.RLock()
        self.db=sqlite3.connect(self.path,check_same_thread=False)
        self.db.row_factory=sqlite3.Row
        with self._lock,self.db:
            self.db.execute("PRAGMA busy_timeout=5000")
            self.db.execute("""CREATE TABLE IF NOT EXISTS radio_arcade_world_scores(
                reporter TEXT NOT NULL, player TEXT NOT NULL,
                game_id INTEGER NOT NULL, score INTEGER NOT NULL,
                source TEXT NOT NULL, reported_at INTEGER NOT NULL,
                sfi INTEGER, kp INTEGER,
                PRIMARY KEY (reporter,player,game_id))""")
            present={r[1] for r in self.db.execute("PRAGMA table_info(radio_arcade_world_scores)")}
            if "sfi" not in present:
                self.db.execute("ALTER TABLE radio_arcade_world_scores ADD COLUMN sfi INTEGER")
            if "kp" not in present:
                self.db.execute("ALTER TABLE radio_arcade_world_scores ADD COLUMN kp INTEGER")

    def close(self):
        with self._lock:self.db.close()

    def ingest(self,report):
        reporter,scores=validate_report(report)
        updated=0
        now=int(time.time())
        with self._lock,self.db:
            for call,player,gid,score,source,sfi,kp in scores:
                current=self.db.execute("""SELECT score FROM radio_arcade_world_scores
                    WHERE reporter=? AND player=? AND game_id=?""",
                    (call,player,gid)).fetchone()
                if current and current["score"]>=score:
                    continue
                self.db.execute("""INSERT INTO radio_arcade_world_scores
                    (reporter,player,game_id,score,source,reported_at,sfi,kp)
                    VALUES (?,?,?,?,?,?,?,?) ON CONFLICT(reporter,player,game_id)
                    DO UPDATE SET score=excluded.score,source=excluded.source,
                                  reported_at=excluded.reported_at,
                                  sfi=excluded.sfi,kp=excluded.kp""",
                    (call,player,gid,score,source,now,sfi,kp))
                updated+=1
        return {"ok":True,"reporter":reporter,"accepted":updated,
                "received":len(scores),"unverified":True}

    def leaderboard(self,*,game_id=None,limit=100):
        if type(limit) is not int or not 1<=limit<=500:
            raise ValueError("invalid limit")
        if game_id is not None and (type(game_id) is not int or not 1<=game_id<=255):
            raise ValueError("invalid game ID")
        with self._lock:
            sql="""SELECT game_id,player,MAX(score) AS score,
                    COUNT(DISTINCT reporter) AS reporters,
                    MAX(sfi) AS sfi, MAX(kp) AS kp
                 FROM radio_arcade_world_scores"""
            params=[]
            if game_id is not None:
                sql+=" WHERE game_id=?";params.append(game_id)
            sql+=" GROUP BY game_id,player ORDER BY score DESC,reporters DESC,player LIMIT ?"
            params.append(limit)
            rows=self.db.execute(sql,params).fetchall()
        return {"scores":[{**dict(row),"unverified":True} for row in rows],
                "unverified":True,"scoring_version":2}


def make_scoreboard_app(db):
    """Drop-in WSGI app: mount on DX Cluster host under these routes."""
    def respond(start,status,obj):
        body=json.dumps(obj,separators=(",",":"),ensure_ascii=True).encode()
        start(status,[("Content-Type","application/json; charset=utf-8"),
                      ("Cache-Control","no-store"),("Content-Length",str(len(body)))])
        return [body]

    def app(environ,start_response):
        path=environ.get("PATH_INFO","")
        method=environ.get("REQUEST_METHOD","")
        try:
            if method=="POST" and path=="/api/arcade/scores":
                size=int(environ.get("CONTENT_LENGTH") or "0")
                if not 1<=size<=MAX_BODY:
                    raise ValueError("score report body too large or empty")
                data=json.loads(environ["wsgi.input"].read(size))
                return respond(start_response,"200 OK",db.ingest(data))
            if method=="GET" and path=="/api/arcade/leaderboard":
                params=parse_qs(environ.get("QUERY_STRING",""))
                game=int(params["game_id"][0]) if "game_id" in params else None
                limit=int(params.get("limit",["100"])[0])
                return respond(start_response,"200 OK",db.leaderboard(game_id=game,limit=limit))
            if method=="GET" and path=="/arcade/scoreboard":
                data=db.leaderboard(limit=250)
                from .games import builtin_registry
                names={g.game_id:g.name for g in builtin_registry().catalog()}
                names[19]="Globus Geography"
                rows="".join(
                    '<tr><td>'+escape(names.get(r["game_id"],"Game #"+str(r["game_id"])))+
                    '</td><td>'+escape(r["player"])+
                    '</td><td>'+str(r["score"])+
                    '</td><td>'+str(r["reporters"])+"</td></tr>"
                    for r in data["scores"])
                html=("<!doctype html><html lang='en'><head><meta charset='utf-8'>"
                    "<meta name='viewport' content='width=device-width,initial-scale=1'>"
                    "<title>Radio Arcade · World Scoreboard</title>"
                    "<style>body{font:1rem system-ui;margin:0;background:#0b2030;color:#f4f8fa}"
                    "main{max-width:780px;margin:auto;padding:24px}h1{color:#f1d68f}"
                    "table{width:100%;border-collapse:collapse}td,th{padding:10px;"
                    "border-bottom:1px solid #385264;text-align:left}"
                    "tr:nth-child(odd){background:#183145}"
                    "p{line-height:1.55;color:#b8d0da}</style></head><body><main>"
                    "<h1>🌐 Radio Arcade World Scoreboard</h1><p>Community-reported "
                    "personal bests heard by participating stations. All claims are "
                    "unverified; callsigns are not proof of identity. Reporter counts "
                    "indicate distinct submitting stations, not independent verification.</p>"
                    "<table><thead><tr><th>Game</th><th>Player callsign</th>"
                    "<th>Best / 1,000</th><th>Reporters</th></tr></thead><tbody>"
                    + rows + "</tbody></table></main></body></html>").encode()
                start_response("200 OK",[("Content-Type","text/html; charset=utf-8"),
                                            ("Content-Length",str(len(html)))])
                return [html]
            return respond(start_response,"404 Not Found",{"error":"not found"})
        except (ValueError,TypeError,KeyError,json.JSONDecodeError) as exc:
            return respond(start_response,"400 Bad Request",{"error":str(exc)})
    return app


def main():
    import argparse
    from wsgiref.simple_server import make_server
    p=argparse.ArgumentParser(description="Mountable DX Cluster score extension")
    p.add_argument('--db',default='radio-arcade-world-scores.sqlite3')
    p.add_argument('--bind',default='127.0.0.1')
    p.add_argument('--port',type=int,default=8776)
    args=p.parse_args()
    db=WorldScoreboard(args.db)
    try:
        with make_server(args.bind,args.port,make_scoreboard_app(db)) as server:
            print(f'DX Cluster score extension on {args.bind}:{args.port}',flush=True)
            server.serve_forever()
    finally:db.close()


if __name__=='__main__':main()
