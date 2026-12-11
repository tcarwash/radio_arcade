"""Scoreboard totals span questions and persist across event boundaries."""
from radio_arcade.live_games import LiveGames,submission


def test_event_scores_accumulate_across_revealed_questions_and_all_time_persists(tmp_path):
    path=tmp_path/'host.sqlite3'
    live=LiveGames(path)
    live.start(60,mode='manual',game='trivia')
    for question in range(2):
        r=live.snapshot()['round']
        correct=live.db.execute('SELECT correct FROM live_rounds WHERE code=?',
                                (int(r['code'],16),)).fetchone()[0]
        assert live.receive(submission('AG7SU',r['code'],'ABCD'[correct]))
        assert live.reveal()
        expected=100 if question==0 else 210
        snapshot=live.snapshot()
        assert snapshot['game'][0]['callsign']=='AG7SU'
        assert snapshot['game'][0]['points']==expected
        assert snapshot['all_time'][0]['points']==expected
        if question==0:live.next_round('trivia')
    live.end()
    live.close()
    live=LiveGames(path)
    assert live.snapshot()['all_time'][0]['points']==210
    live.start(60,mode='manual',game='trivia')
    assert live.snapshot()['game']==[]
    assert live.snapshot()['all_time'][0]['points']==210
    live.close()
