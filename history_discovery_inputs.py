"""Admit reviewed, development-only samples for scalable alpha research."""
from contextlib import closing, contextmanager
from hashlib import sha256
import json
from math import log, sqrt
import os
from pathlib import Path
import sqlite3
import stat
import time

import history_alpha as prospective
from history_features import DAY
from history_inputs import SPAN, SYMBOLS, digest, encode

VERSION = 'alpha-development-dataset-v1'
FIT_DAYS, SCREEN_DAYS, ASSESSMENT_DAYS = 56, 84, 196
EARLIEST = 1_798_761_600  # January 1 2027 UTC
MECHANISMS = {
    'momentum': 'market_event', 'breakout': 'market_event', 'impulse': 'market_event',
    'volume_change': 'volume', 'trade_change': 'volume', 'buy_share': 'volume',
    'volatility': 'volatility', 'volatility_change': 'volatility', 'bar_range': 'volatility',
    'relative_strength': 'cross_market', 'peer_momentum': 'cross_market', 'agreement': 'cross_market',
    'spread': 'liquidity', 'depth': 'liquidity', 'imbalance': 'liquidity',
}
FEATURES = tuple(MECHANISMS)
FIELDS = {'version', 'scope', 'start', 'packet_sha256', 'bar_source', 'book_source', 'rights',
          'provenance', 'protected_partitions', 'validation_registry'}


def calendar(start):
    fit_stop = start + FIT_DAYS * DAY
    screen_start = fit_stop + DAY
    screen_stop = screen_start + SCREEN_DAYS * DAY
    assessment_start = screen_stop + DAY
    return dict(fit=(start, fit_stop), screen=(screen_start, screen_stop),
                assessment=(assessment_start, assessment_start + ASSESSMENT_DAYS * DAY))


def _object(pairs):
    result = {}
    for key, value in pairs:
        if key in result:
            raise ValueError('duplicate JSON field in development evidence')
        result[key] = value
    return result


def parse(value):
    return json.loads(value, object_pairs_hook=_object)


def read_review(path):
    with _regular(path) as handle:
        raw = handle.read(32 * 1024 + 1)
    if len(raw) > 32 * 1024:
        raise ValueError('development review exceeds the document limit')
    return parse(raw)


@contextmanager
def _regular(path):
    with os.fdopen(os.open(path, os.O_RDONLY | os.O_NOFOLLOW | os.O_NONBLOCK), 'rb') as handle:
        if not stat.S_ISREG(os.fstat(handle.fileno()).st_mode):
            raise ValueError('development input must be a regular file')
        yield handle


def _pin(value):
    return isinstance(value, str) and prospective.HEX.fullmatch(value) is not None


def _name(value):
    return isinstance(value, str) and prospective.NAME.fullmatch(value) is not None


def verify(review, approval):
    if (not isinstance(review, dict) or set(review) != FIELDS or review['version'] != VERSION
            or review['scope'] != 'development_only' or not _pin(review['packet_sha256'])
            or not _name(review['bar_source']) or not _name(review['book_source'])
            or review['bar_source'] == review['book_source']):
        raise ValueError('expected distinct approved bar and book sources and a development-only review')
    if not _pin(approval) or digest(review) != approval:
        raise ValueError('development review differs from the independently approved SHA-256')
    start = review['start']
    if type(start) is not int or not EARLIEST <= start < 4_000_000_000 or start % DAY:
        raise ValueError('development calendar must start at a new UTC day in 2027 or later')
    stop = calendar(start)['assessment'][1]
    rights = review['rights']
    if not isinstance(rights, dict) or set(rights) != {review['bar_source'], review['book_source']}:
        raise ValueError('separate development and retention rights are required for both sources')
    for right in rights.values():
        if (not isinstance(right, dict) or set(right) != {'grant_sha256', 'allow', 'from', 'through'}
                or not _pin(right['grant_sha256']) or right['allow'] != ['development', 'retain']
                or type(right['from']) is not int or type(right['through']) is not int
                or not right['from'] <= start < stop <= right['through']):
            raise ValueError('source rights do not cover this development partition and retention')
    provenance = review['provenance']
    if (not isinstance(provenance, dict)
            or set(provenance) != {'reviewer', 'receipt_catalog_sha256', 'acquisition_clocks', 'origin'}
            or not _name(provenance['reviewer']) or not _pin(provenance['receipt_catalog_sha256'])
            or provenance['acquisition_clocks'] != 'verified'
            or provenance['origin'] not in ('market_reviewed', 'synthetic')):
        raise ValueError('independently reviewed receipt provenance and acquisition clocks are required')
    if provenance['origin'] == 'market_reviewed' and stop + DAY > time.time():
        raise ValueError('a market development packet must belong to a settled calendar')
    registry_name = review['validation_registry']
    if not isinstance(registry_name, str):
        raise ValueError('declare the canonical prospective registry in the approved review')
    registry = Path(registry_name)
    if not registry.is_absolute() or registry.resolve() != registry:
        raise ValueError('the prospective registry path must be absolute and canonical')
    protected = review['protected_partitions']
    if not isinstance(protected, list) or len(protected) > 256:
        raise ValueError('invalid reviewed list of protected partitions')
    for window in protected:
        if (not isinstance(window, dict) or set(window) != {'start', 'stop', 'ref'} or not _name(window['ref'])
                or type(window['start']) is not int or type(window['stop']) is not int
                or not 0 <= window['start'] < window['stop']):
            raise ValueError('invalid protected partition')
        if window['start'] < stop and window['stop'] > start:
            raise ValueError('development overlaps an independently protected partition')
    return stop


@contextmanager
def protection(review, stop, expected=None):
    path = Path(review['validation_registry'])
    if path.is_symlink() or path.resolve() != path:
        raise ValueError('prospective registry path no longer matches the approved path')
    before = path.stat()
    binding = before.st_dev, before.st_ino
    if not stat.S_ISREG(before.st_mode) or (expected is not None and binding != expected):
        raise ValueError('approved prospective registry file identity changed')
    with closing(sqlite3.connect(path.as_uri() + '?mode=ro', uri=True, timeout=5)) as connection:
        connection.execute('PRAGMA trusted_schema=OFF')
        connection.execute('BEGIN')
        if connection.execute('PRAGMA application_id').fetchone()[0] != prospective.APP_ID:
            raise ValueError('approved validation path does not contain a V2.4 registry')
        if connection.execute('PRAGMA journal_mode').fetchone()[0] not in ('delete', 'truncate', 'persist'):
            raise ValueError('prospective calendar requires a rollback-journal read lock')
        if connection.execute('SELECT 1 FROM registrations WHERE start<? AND stop>?',
                              (stop, review['start'])).fetchone():
            raise ValueError('development overlaps a V2.4 prospective reservation')
        after = path.stat()
        if (after.st_dev, after.st_ino) != binding:
            raise ValueError('approved prospective registry file identity changed')
        yield binding


def _features(raw, event):
    if event.momentum is not None:
        older, recent = raw['warmup'][:12], raw['warmup'][12:]

        def returns(bars):
            return [log(bar[5]) - log(bar[2]) for bar in bars]

        def rms(values):
            return sqrt(sum(value * value for value in values) / len(values))

        fresh, previous = returns(recent), returns(older)
        volume = sum(bar[6] for bar in recent)
        total = sum(bar[6] for bar in older)
        moves = dict(momentum=sum(fresh), breakout=log(recent[-1][5]) - log(max(bar[3] for bar in older)),
                     impulse=sum(fresh[-3:]), buy_share=sum(bar[8] for bar in recent) / volume if volume else None,
                     volume_change=log((1 + volume) / (1 + total)),
                     trade_change=log((1 + sum(bar[7] for bar in recent)) / (1 + sum(bar[7] for bar in older))),
                     volatility=rms(fresh), volatility_change=rms(fresh) - rms(previous),
                     bar_range=max(log(bar[3]) - log(bar[4]) for bar in recent))
    else:
        moves = {}
    if event.book is not None:
        _, _, bid, ask, bid_size, ask_size = raw['quote']
        moves.update(spread=20_000 * (ask - bid) / (ask + bid), depth=log(bid_size + ask_size),
                     imbalance=(bid_size - ask_size) / (bid_size + ask_size))
    return moves


def _observations(batch, splits):
    for event, features in batch:
        peer = next((values.get('momentum') for other, values in batch if other.symbol != event.symbol), None)
        if peer is not None and features.get('momentum') is not None:
            own = features['momentum']
            features.update(relative_strength=own - peer, peer_momentum=peer, agreement=own * peer)
        for phase, (start, stop) in splits.items():
            if start <= event.decision and event.settled < stop:
                yield (phase, event.decision, event.symbol, event.entry, event.settled, event.actual,
                       encode([features.get(name) for name in FEATURES]), encode(event.path),
                       event.bar_receipt, event.book_receipt)
                break


def observations(path, review, stop):
    """Hash and parse one bounded stream in an atomic import transaction."""
    guard = dict(start=review['start'], stop=stop, bar_source=review['bar_source'], book_source=review['book_source'])
    max_records = (stop - review['start']) * len(SYMBOLS) // prospective.HORIZON
    splits, hasher = calendar(review['start']), sha256()
    batch, last_paths = [], {}
    previous = None
    with _regular(path) as handle:
        for count in range(max_records + 1):
            raw = handle.readline(24 * 1024 + 1)
            if not raw:
                break
            if len(raw) > 24 * 1024 or count == max_records:
                raise ValueError('development packet exceeds the reviewed calendar bounds')
            hasher.update(raw)
            item = parse(raw)
            event = prospective._episode(item, guard)
            key = event.decision, event.symbol
            if previous is not None and key <= previous:
                raise ValueError('duplicate or unordered development event')
            prior_entry, prior_bars = last_paths.get(event.symbol, (0, ()))
            for i, bar in enumerate(item['warmup']):
                stamp = event.decision - (prospective.WARMUP + 1 - i) * SPAN
                offset = (stamp - prior_entry) // SPAN
                if 0 <= offset < len(prior_bars) and prior_bars[offset] != bar:
                    raise ValueError('development warm-up conflicts with earlier retained target')
            last_paths[event.symbol] = event.entry, item['target']
            if previous is not None and previous[0] != event.decision:
                yield from _observations(batch, splits)
                batch = []
            batch.append((event, _features(item, event)))
            previous = key
    if previous is None or hasher.hexdigest() != review['packet_sha256']:
        raise ValueError('development packet does not match the reviewed source hash')
    yield from _observations(batch, splits)
