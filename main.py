"""Two independent processes: hourly research and a short-cadence paper supervisor."""
import argparse
from contextlib import nullcontext
import json
import logging
import os
import sqlite3
import sys
import time
from datetime import datetime, timedelta
from pathlib import Path
from zoneinfo import ZoneInfo

import pandas as pd
from config import Settings
from paper_store import init, db, get, put, now, retain_wal_files
from paper_order_policy import WriterBusy, writer_lock
from executor import PAPER
from learning_runtime import LearningRecoveryRequired, observe_new_bars
from market_time import equity_sessions
from regime_detector import point_in_time_regimes
from research import REGIMES

ROOT = Path(__file__).resolve().parent


def research_tick(path, settings, ingest, mutator, admission=None, *,
                  research_origin="historical", proposal_provider=None, learning_clock=None, outcome_intake=None,
                  observation_batch=None, measure_phase=nullcontext, replay_poll=None):
    from research import ingest_observations, review
    from research_consumers import run_consumer, sqlite_contended, unavailable
    from research_director import direct
    from research_experience import sync_experience
    if (getattr(ingest, 'equity_inbox', None) is not None and ingest.equity_inbox.origin == "synthetic"
            and research_origin != "synthetic"):
        raise ValueError("synthetic equity input requires a synthetic research tick")
    train, test = ingest.get_train_test_split()
    with db(path, True) as c:
        put(c, 'ingestion_diagnostics', json.dumps(ingest.diagnostics))
    results = {}
    by_time = {}
    if observation_batch is None:
        observation_batch = train, test
    elif research_origin != 'synthetic':
        raise ValueError('observation overrides require an explicitly synthetic research tick')
    if any(not part.empty for part in observation_batch):
        with measure_phase('observations'):
            ingest_observations(path, *observation_batch)
    if outcome_intake is not None:
        results['supervisor_outcomes'] = run_consumer(path, 'supervisor_outcomes', lambda: outcome_intake(path))
        if results['supervisor_outcomes'].get('state') == 'store_unavailable':
            return dict(results, tick=unavailable('consumer_store'))
    # A sidecar recovery incident must not suppress other research consumers.
    try:
        with measure_phase('learning'):
            results['learning'] = observe_new_bars(path, settings, clock=learning_clock)
    except (OSError, ValueError, RuntimeError, sqlite3.Error) as exc:
        if isinstance(exc, sqlite3.Error):
            if sqlite_contended(exc):
                return dict(results, tick=unavailable('learning_store'))
            raise
        reason = str(exc) if isinstance(exc, LearningRecoveryRequired) else type(exc).__name__
        results['learning'] = {'reason': reason, 'state': 'recovery_required', 'at': now(),
                               'next_action': 'Verify the bound operational and learning databases before resuming.'}
        with db(path, True) as c:
            put(c, 'learning_progress', json.dumps(results['learning']))
    if not train.empty and not test.empty:
        frame = pd.concat([train, test]).sort_index()
        labels, summary = point_in_time_regimes(frame)
        equity = ~labels.index.get_level_values('symbol').str.contains('/', regex=False)
        by_time = {t.isoformat(): label for t, label in labels[equity].groupby(level='timestamp').first().items()}
        if by_time:
            from research_signals import observe
            cut = max(by_time)
            symbols = frame.xs(pd.Timestamp(cut), level='timestamp').index
            with db(path, True) as c:
                observe(c, cut, by_time[cut], (symbol for symbol in symbols if '/' not in symbol))
        for scope in REGIMES:
            regime = dict(summary, label=scope, observed_regime=summary['label'], observed_by_time=by_time)
            if admission is not None and not admission.eligible():
                results[scope] = {"state":"waiting", "reason":"available_memory"}
                continue
            try:
                results[scope] = review(path, settings, train, test, regime, mutator, observations_committed=True,
                                        legacy_tournament=False)
            except Exception as exc:
                # Preserve independent scopes and publish the failure without provider payloads.
                results[scope] = {'error': type(exc).__name__}
                with db(path, True) as c:
                    put(c, 'entry_gate_' + scope, 'closed')
    else:
        results['ingestion'] = 'insufficient_history'
    from campaign_evidence import expire_campaigns
    scheduled_replay = (('experimental_replay', lambda: replay_poll(path)),) if replay_poll else ()
    consumers = (
        *scheduled_replay,
        ('closed_campaigns', lambda: expire_campaigns(path)),
        ('experience', lambda: sync_experience(path, origin='synthetic' if research_origin == 'synthetic' else None)),
        ('director', lambda: direct(path, settings, train, by_time, origin=research_origin,
                                    provider=proposal_provider, admission=admission, adaptive=True)),
    )
    if research_origin == 'historical':
        from discovery_scheduler import discovery_tick
        consumers += (('cross_market_discovery', lambda: discovery_tick(path, settings, train, admission=admission)),)
    for name, consume in consumers:
        with measure_phase(name):
            results[name] = run_consumer(path, name, consume)
        if isinstance(results[name], dict) and results[name].get('state') == 'store_unavailable':
            results['tick'] = unavailable('consumer_store')
            return results
    try:
        with db(path, True) as c:
            put(c, 'research_scope_status', json.dumps(results))
            if by_time:
                cut = max(by_time)
                if cut > get(c, 'research_completed_review_tick', ''):
                    put(c, 'research_completed_review_tick', cut)
    except sqlite3.OperationalError as error:
        if not sqlite_contended(error):
            raise
        results['tick'] = unavailable('record_tick')
    return results


def seconds_to_next_observation(stamp):
    # Equity intervals close on exchange-local half hours and at the actual close.
    local_day = datetime.fromtimestamp(stamp, ZoneInfo('America/New_York')).date()
    sessions = equity_sessions(local_day, local_day + timedelta(days=2))
    future = [cut + 15 for day in sessions for cut in day.cuts if cut + 15 > stamp]
    # UTC-hourly crypto observations have a separate schedule.
    next_crypto = ((int(stamp) - 15) // 3600 + 1) * 3600 + 15
    return max(1, min([next_crypto, *future]) - stamp)


class SecretRedactingFilter(logging.Filter):

    def __init__(self):
        super().__init__()
        self.values = [v for k, v in os.environ.items() if v and any((x in k.upper() for x in ('KEY', 'TOKEN', 'SECRET', 'PASSWORD')))]

    def filter(self, r):
        text = r.getMessage()
        for v in self.values:
            text = text.replace(v, '[redacted]')
        r.msg = text
        r.args = ()
        r.exc_info = None
        r.exc_text = None
        r.stack_info = None
        return True

class ServiceFormatter(logging.Formatter):
    def format(self, record):
        return json.dumps({"at": now(), "level": record.levelname, "event": record.getMessage()})


def main():
    p = argparse.ArgumentParser()
    p.add_argument('role', choices=['research', 'supervise', 'check', 'preflight', 'import-rules'], nargs='?', default='research')
    p.add_argument('--once', action='store_true')
    p.add_argument('--legacy-db')
    args = p.parse_args()
    if args.role == 'research':
        # Research runs with its own service environment, without supervisor secrets.
        from data_ingestor import require_research_environment
        require_research_environment()
        s = Settings.load(str(ROOT / 'research.env'))
        require_research_environment()
    else:
        s = Settings.load(str(ROOT / '.env'))
    if s.alpaca.base_url.rstrip('/') != PAPER:
        raise SystemExit('Not a paper endpoint. No trading client was created.')
    if args.role in ('research', 'supervise', 'preflight'):
        from role_state import private_state_path
        os.umask(0o077)
        try:
            path = private_state_path(args.role)
        except (OSError, ValueError) as exc:
            p.error(f'isolated service state unavailable ({type(exc).__name__}): configure the private role database')
        path = init(path, role='research' if args.role == 'research' else 'supervisor')
    else:
        path = init(os.getenv('PAPER_DB', str(ROOT / 'data' / 'hourly-paper.sqlite')))
    if args.role == 'check':
        print('Paper configuration and isolated schema ready; no broker contacted.')
        return
    if args.role == 'preflight':
        from executor import AlpacaPaper, StrategyExecutor
        try:
            with writer_lock(path, suffix=".supervise.lock"):
                _, ok = StrategyExecutor(path, AlpacaPaper(s), s).reconcile_trades()
        except WriterBusy:
            raise SystemExit("Stop the Phoenix supervisor before standalone preflight.") from None
        print('Paper snapshot reconciled. No order submitted.' if ok else 'Paper snapshot unknown. Stop and inspect the dedicated paper account.')
        raise SystemExit(0 if ok else 1)
    if args.role == 'import-rules':
        from rule_review import import_rules
        if not args.legacy_db:
            p.error('--legacy-db required')
        print('Reviewed legacy rules:', import_rules(path, args.legacy_db))
        return
    try:
        with writer_lock(path, suffix=f".{args.role}.lock"), retain_wal_files(path):
            run_role(args, s, path)
    except WriterBusy:
        print("Another process owns this role for the ledger.", file=sys.stderr)
        raise SystemExit(78) from None


def run_role(args, s, path):
    if args.role == 'supervise':
        with db(path, True) as connection:
            put(connection, 'allocation_limit_usd', s.risk.max_capital_usd)
    # Private client diagnostics must not propagate HTTP headers, bodies or URLs.
    log = logging.getLogger('paper_daemon')
    log.propagate = False
    log.setLevel(s.runtime.log_level)
    handler = logging.StreamHandler()
    handler.setFormatter(ServiceFormatter())
    handler.addFilter(SecretRedactingFilter())
    log.addHandler(handler)
    logging.getLogger().addHandler(logging.NullHandler())
    if args.role == 'research':
        from replay_scheduler import configured as configured_replay
        if configured_replay() is not None:
            raise ValueError("managed replay requires a complete reviewed recovery contract; use the isolated pilot")
        from data_ingestor import DataIngestor
        from llm_mutator import LLMMutator
        from equity_intake import configured as configured_equity
        from research_admission import MemoryAdmission
        admission = MemoryAdmission(path)
        ingest = DataIngestor(s, None, observation_path=path, equity_inbox=configured_equity(), admission=admission)
        mut = LLMMutator(s)
        from transfer_service import configured_research
        transfer = configured_research()

        def tick():
            return research_tick(path, s, ingest, mut, admission,
                                 outcome_intake=transfer.poll if transfer else None)
    else:
        from executor import StrategyExecutor, AlpacaPaper
        from transfer_service import configured_supervisor
        from experimental_paper_authority import PROFILE
        profile = os.getenv("PHOENIX_EXECUTION_PROFILE")
        if profile == PROFILE:
            from experimental_paper import ExperimentalPaperExecutor, UNAVAILABLE
            try:
                adapter = ExperimentalPaperExecutor(path, s)
            except UNAVAILABLE:
                raise SystemExit("Experimental paper admission is unavailable. Supervisor dispatch remains closed.") from None
        elif not profile:
            adapter = StrategyExecutor(path, AlpacaPaper(s), s)
        else:
            raise SystemExit("Unknown execution profile. Supervisor dispatch remains closed.")
        transfer = configured_supervisor(adapter)

        def tick():
            result = adapter.sync_positions()
            if transfer:
                try:
                    transfer.poll()
                except (OSError, ValueError, TypeError, KeyError, sqlite3.Error, WriterBusy) as error:
                    log.warning('supervisor_transfer_waiting (%s)', type(error).__name__)
            return result
    consecutive_errors = 0
    while True:
        try:
            result = tick()
            attempt = os.getenv('PHOENIX_RECOVERY_ATTEMPT')
            unavailable = (args.role == 'research' and result.get('tick', {}).get('state') == 'store_unavailable')
            if unavailable:
                log.warning('research_store_unavailable')
            else:
                with db(path, True) as c:
                    put(c, args.role + '_heartbeat', now())
                    put(c, args.role + '_revision', os.getenv('PHOENIX_REVISION', 'unknown'))
                log.info('%s_tick_completed', args.role)
            if attempt:
                try:
                    from dashboard.posted_view import publish, publish_research
                    revision = os.getenv('PHOENIX_REVISION')
                    if args.role == 'supervise':
                        publish(path, '/var/lib/phoenix/telemetry/dashboard/view.json',
                                '/var/lib/phoenix/telemetry/routing/status.json', revision, attempt)
                    else:
                        publish_research(path, '/var/lib/phoenix/telemetry/research/view.json', revision, attempt,
                                         live=result)
                except (OSError, ValueError, sqlite3.Error, KeyError, TypeError) as error:
                    log.error("display_projection_unavailable (%s)", type(error).__name__)
            consecutive_errors = 0
        except Exception as e:
            from research_consumers import sqlite_contended
            consecutive_errors += 1
            busy = args.role == 'research' and isinstance(e, sqlite3.OperationalError) and sqlite_contended(e)
            if args.role == 'research' and not busy:
                with db(path,True) as c:
                    for rl in REGIMES:
                        put(c, f'entry_gate_{rl}', 'closed')
            if busy:
                log.warning('research_store_unavailable')
            else:
                log.error('%s unavailable (%s); no automatic replay of submissions', args.role, type(e).__name__)
            if args.once or consecutive_errors >= 3:
                raise SystemExit(1)
            time.sleep(20)
            continue
        if args.once:
            return
        if args.role == 'supervise':
            time.sleep(10)
        else:
            admission.wait(seconds_to_next_observation(time.time()))
if __name__ == '__main__':
    main()
