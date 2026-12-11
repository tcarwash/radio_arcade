"""Deterministic, bundled NCVEC amateur-radio exam questions for Arcade Live.

Version ncvec-2026-v1 is frozen for eight-character game-code decoding. The
question order and eight answer permutations are part of the wire *metadata*
protocol and must not be modified in-place; release a new version instead.
Original question pools are public domain, attribution included in JSON.
"""
from __future__ import annotations
import json
from functools import lru_cache
from itertools import permutations
from pathlib import Path
import random

BANK_FILE = Path(__file__).with_name('data') / 'ncvec-2026-v1.json'
# Balanced across the four positions for the correct response (two each).
_PERMS = tuple(permutations(range(4)))
TRIVIA_PERMUTATIONS = tuple(_PERMS[i] for i in (0,6,8,9,5,19,22,23))
TRIVIA_ID_BITS = 11
TRIVIA_PERM_BITS = 3
TRIVIA_BANK_CAPACITY = 1 << TRIVIA_ID_BITS


@lru_cache(maxsize=1)
def bank_rows():
    data=json.loads(BANK_FILE.read_text(encoding='utf-8'))
    if data.get('format')!='arcade-ncvec-2026-v1':
        raise ValueError('Unsupported NCVEC trivia bank version')
    raw=data['questions']
    if len(raw)>TRIVIA_BANK_CAPACITY or not raw or data.get('question_count')!=len(raw):
        raise ValueError('NCVEC trivia bank does not fit extended codes')
    rows=[]
    for item in raw:
        if len(item)!=7 or len(item[0])!=5 or len(item[2:6])!=4:
            raise ValueError('Invalid NCVEC question row')
        qid,question,*answers_and_correct=item
        answers=answers_and_correct[:4]
        correct=answers_and_correct[4]
        if type(correct) is not int or not 0<=correct<4:
            raise ValueError('Invalid NCVEC answer index')
        # Existing LiveGames.QUESTIONS API assumes the first answer is correct.
        ordered=[answers[correct]]+[a for i,a in enumerate(answers) if i!=correct]
        rows.append((qid,question,tuple(ordered)))
    return tuple(rows)


def trivia_questions():
    return tuple((q,*choices) for _id,q,choices in bank_rows())


def trivia_identifier(index):
    return bank_rows()[index][0]


_STORM_KEYWORDS = (
    'propagat', 'ionospher', 'skip', 'solar', 'geomagnetic', 'flare',
    'sunspot', 'muf', 'luf', 'f2', 'f-layer', 'e-layer', 'd-layer',
    'nvis', 'blackout', 'antenna', 'dipole', 'yagi', 'swr', 'feedline',
    'coax', 'balun', 'emergency', 'ares', 'races', 'emcomm', 'beacon',
)


def is_storm_weighted_question(question_text: str) -> bool:
    low = str(question_text or '').lower()
    return any(kw in low for kw in _STORM_KEYWORDS)


def select_trivia_index(seen, *, prop_state=None, rng=None) -> int:
    """Select an unseen trivia index, weighting propagation/antenna/emcomm during storms/blackouts."""
    rows = bank_rows()
    candidates = [i for i in range(len(rows)) if i not in seen] or list(range(len(rows)))
    chooser = rng or random
    mod = getattr(prop_state, 'code', None) if prop_state is not None else None
    if mod in ('STORM', 'BLACKOUT'):
        weights = [4 if is_storm_weighted_question(rows[i][1]) else 1 for i in candidates]
        return chooser.choices(candidates, weights=weights, k=1)[0]
    return chooser.choice(candidates)
