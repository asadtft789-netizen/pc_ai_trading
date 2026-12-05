#!/usr/bin/env python3
"""Incident inventory for equity/2026-12-04. No queries on live SQLite files."""
import argparse
from contextlib import closing
from datetime import datetime, timezone
from hashlib import sha256
import json
import os
from pathlib import Path
import re
import shlex
import shutil
import sqlite3
import stat
import subprocess
import tempfile


DAY = '2026-12-04'
KEY = 'equity/' + DAY
RESEARCH = '/var/lib/phoenix/research/research.sqlite'
SUPERVISOR = '/var/lib/phoenix/authorization/operational.sqlite'
SHARED = '/var/lib/phoenix/state/operational.sqlite'
DIST = '/srv/phoenix-dist/research/research.sqlite'
MANIFEST = 'manifest.json'
MAX_FILE = 512 * 1024**2
MAX_TOTAL = 2 * 1024**3
MAX_FILES = 160
HEX = re.compile(r'[0-9a-f]{64}\Z')
DBS = {'research.sqlite', 'supervisor.sqlite', 'operational.sqlite', 'hourly-paper.sqlite',
       'memory.sqlite', 'paper.sqlite', 'december-04.sqlite'}
SERVICE_KEYS = {'PHOENIX_RESEARCH_DB', 'PHOENIX_SUPERVISOR_DB', 'PAPER_DB'}


def utc():
    return datetime.now(timezone.utc).isoformat()


def digest(value):
    return sha256(json.dumps(value, sort_keys=True, separators=(',', ':'), allow_nan=False).encode()).hexdigest()


def file_digest(path):
    out = sha256()
    with path.open('rb') as stream:
        for block in iter(lambda: stream.read(131072), b''):
            out.update(block)
    return out.hexdigest()


def info(path):
    if path.resolve() != path:
        raise ValueError('noncanonical path or symlink')
    result = path.lstat()
    if not stat.S_ISREG(result.st_mode) or result.st_nlink != 1:
        raise ValueError('expected a single-link regular file')
    return result


def read_json(path):
    before = info(path)
    if before.st_size > 4 * 1024**2:
        raise ValueError('metadata exceeds audit size limit')
    raw = path.read_bytes()
    after = info(path)
    if attrs(before) != attrs(after):
        raise ValueError('metadata changed during inspection')
    content = json.loads(raw)
    if not isinstance(content, dict):
        raise ValueError('expected structured custody metadata')
    return content, sha256(raw).hexdigest()


def attrs(row):
    return row.st_dev, row.st_ino, row.st_size, row.st_mtime_ns, row.st_ctime_ns


def inventory(root, depth, wanted):
    """Bounded enumeration of known custody directories, without following symlinks."""
    collected = []
    if not root.exists():
        return {'state': 'missing', 'matches': collected}
    if root.resolve() != root or not root.is_dir():
        return {'state': 'unsafe_root', 'matches': collected}
    errors = []
    skipped = {'venv', '.venv', 'skills', '.git', '__pycache__', 'node_modules', '.cache'}
    start_dev = root.stat().st_dev
    walked = 0
    for folder, dirs, files in os.walk(root, followlinks=False, onerror=lambda e: errors.append(type(e).__name__)):
        path = Path(folder)
        walked += 1
        if walked > 1200 or len(collected) >= MAX_FILES:
            return {'state': 'limited', 'matches': collected[:MAX_FILES]}
        dirs[:] = sorted(d for d in dirs if d not in skipped and not d.startswith('.') and
                         not (path / d).is_symlink() and (path / d).stat().st_dev == start_dev)
        if len(path.relative_to(root).parts) >= depth:
            dirs[:] = []
        collected.extend(path / name for name in sorted(files) if wanted(name))
    return {'state': 'unreadable_part' if errors else 'enumerated', 'matches': collected}


def service_inventory(names):
    result, paths = {}, {}
    safe_props = ('LoadState', 'ActiveState', 'User', 'MainPID', 'FragmentPath', 'DropInPaths', 'EnvironmentFiles')
    for name in names:
        try:
            proc = subprocess.run(['systemctl', 'show', name, *['-p' + key for key in safe_props], '-pEnvironment'],
                                  capture_output=True, text=True, timeout=5)
        except (OSError, subprocess.TimeoutExpired) as exc:
            result[name] = {'state': 'unavailable', 'reason': type(exc).__name__}
            continue
        values = dict(line.split('=', 1) for line in proc.stdout.splitlines() if '=' in line)
        row = {key: values[key] for key in safe_props if key in values}
        static_paths = {}
        try:
            for item in shlex.split(values.get('Environment', '')):
                key, _, val = item.partition('=')
                if key in SERVICE_KEYS and Path(val).is_absolute() and Path(val).suffix in ('.db', '.sqlite', '.sqlite3'):
                    static_paths[key] = val
                    paths[Path(val)] = 'installed_unit_state_path_candidate'
        except ValueError:
            row['installed_state_paths_unavailable'] = True
        row['installed_environment_state_paths'] = static_paths
        pid = row.get('MainPID', '0')
        configured = {}
        if pid.isdigit() and int(pid):
            try:
                with (Path('/proc') / pid / 'environ').open('rb') as stream:
                    raw = stream.read(256 * 1024 + 1)
                if len(raw) > 256 * 1024:
                    raise ValueError('process environment exceeds bound')
                for entry in raw.split(b'\0'):
                    key, _, value = entry.partition(b'=')
                    name_of_setting = key.decode('ascii', errors='ignore')
                    if name_of_setting in SERVICE_KEYS:
                        state_path = Path(os.fsdecode(value))
                        if state_path.is_absolute() and state_path.suffix in ('.db', '.sqlite', '.sqlite3'):
                            configured[name_of_setting] = str(state_path)
                            paths[state_path] = 'live_process_state_override'
                        else:
                            configured[name_of_setting] = 'noncanonical_or_unsupported_path'
            except (OSError, ValueError):
                row['process_state_paths_unavailable'] = True
        row['process_state_paths'] = configured
        if proc.returncode:
            row['systemctl_status'] = proc.returncode
        result[name] = row
    return result, paths


def select_rows(connection, kind, identity=None):
    query = 'SELECT id,body,sha256 FROM experiment_records WHERE kind=?'
    args = (kind,)
    if identity is not None:
        query += ' AND id=?'
        args += (identity,)
    for ident, body, recorded in connection.execute(query, args):
        value = json.loads(body)
        if not isinstance(value, dict) or digest([kind, ident, value]) != recorded:
            raise ValueError(f'{kind} record body or checksum is invalid')
        yield ident, value, recorded


def inspect_copy(path):
    with closing(sqlite3.connect(path.as_uri() + '?mode=ro', uri=True, timeout=0)) as con:
        con.execute('PRAGMA trusted_schema=OFF')
        con.execute('PRAGMA query_only=ON')
        con.execute('BEGIN')
        tables = {name for (name,) in con.execute("SELECT name FROM sqlite_schema WHERE type='table'")}
        meta = (dict(con.execute("SELECT k,v FROM meta WHERE k IN ('schema','state_role','operational_store_id',?)",
                                 ('development_reserved/' + DAY,))) if 'meta' in tables else {})
        out = {'schema': meta.get('schema'), 'state_role': meta.get('state_role'),
               'store_id_sha256': sha256(meta['operational_store_id'].encode()).hexdigest()
               if meta.get('operational_store_id') else None,
               'user_version': con.execute('PRAGMA user_version').fetchone()[0]}
        if 'experiment_records' not in tables:
            return out | {'state': 'register_schema_absent', 'partition': None, 'consumption': None,
                          'reserved_partition': None, 'matching_equity_datasets': None,
                          'matching_equity_campaign_calendar': None, 'matching_campaign_budget_rows': None}
        partitions = list(select_rows(con, 'partition', KEY))
        if any(value.get('role') not in ('reserved', 'development') for _, value, _ in partitions):
            raise ValueError('unsupported target partition role')
        consumptions = list(select_rows(con, 'consumption', KEY))
        dataset_hits = []
        for ident, body, seal in select_rows(con, 'dataset'):
            if ident != digest(body) or body.get('scope') not in ('equity', 'crypto'):
                raise ValueError('invalid historical dataset identity or scope')
            if body.get('scope') == 'equity':
                if not isinstance(body.get('sessions'), list) or not isinstance(body.get('reserve'), list):
                    raise ValueError('invalid equity dataset calendar')
                if DAY in body['sessions'] or DAY in body['reserve']:
                    dataset_hits.append({'dataset': ident, 'reserved': DAY in body['reserve'], 'row_sha256': seal})
        campaign_hits = []
        campaign_ids = set()
        equity_campaigns = 0
        for ident, body, seal in select_rows(con, 'campaign'):
            if ident != digest(body) or body.get('scope') not in ('equity', 'crypto'):
                raise ValueError('invalid frozen campaign identity or scope')
            if body['scope'] == 'equity':
                equity_campaigns += 1
                calendar = body.get('calendar')
                if not isinstance(calendar, list) or not calendar or any(
                        not isinstance(window, list) or len(window) != 3 or not isinstance(window[0], str)
                        or any(type(t) is not int for t in window[1:]) or window[1] >= window[2]
                        for window in calendar):
                    raise ValueError('invalid frozen equity campaign calendar')
                for date, opened, closed in calendar:
                    if date == DAY:
                        campaign_ids.add(ident)
                        campaign_hits.append({'campaign': ident, 'session': date,
                                              'open_epoch_utc': opened, 'close_epoch_utc': closed,
                                              'row_sha256': seal})
        budget_hits, budget_2026 = [], 0
        for ident, body, seal in select_rows(con, 'budget'):
            budget_2026 += int(ident.startswith('2026/'))
            if body.get('campaign') in campaign_ids:
                budget_hits.append({'slot': ident, 'campaign': body['campaign'],
                                    'registered_epoch_utc': body.get('at'), 'row_sha256': seal})
        if 'development_batches' in tables:
            legacy_after = con.execute('SELECT max(cut) FROM development_batches').fetchone()[0]
        else:
            legacy_after = None
        return out | {'state': 'queried', 'partition': [{'role': value['role'], 'row_sha256': seal}
                                                       for _, value, seal in partitions],
                      'consumption': [{'dataset': value.get('dataset'), 'family': value.get('family'),
                                       'row_sha256': seal} for _, value, seal in consumptions],
                      'reserved_partition': any(value['role'] == 'reserved' for _, value, _ in partitions),
                      'matching_equity_datasets': dataset_hits, 'matching_equity_campaign_calendar': campaign_hits,
                      'matching_campaign_budget_rows': budget_hits, 'all_2026_campaign_budget_count': budget_2026,
                      'total_equity_campaign_count': equity_campaigns,
                      'total_equity_partition_count': con.execute("SELECT count(*) FROM experiment_records "
                                                                 "WHERE kind='partition' AND id GLOB 'equity/*'").fetchone()[0],
                      'development_debit_on_utc_day_if_recorded': meta.get('development_reserved/' + DAY),
                      'latest_legacy_development_cut': legacy_after}


def source_signature(path):
    out = {'': attrs(info(path))}
    for suffix in ('-wal', '-journal'):
        try:
            out[suffix] = attrs(info(Path(str(path) + suffix)))
        except FileNotFoundError:
            pass
    if out.get('-journal', (0, 0, 0))[2]:
        raise ValueError('live rollback journal present; register evidence unavailable at this instant')
    return out


def safe_copy(path, target, signature):
    with os.fdopen(os.open(path, os.O_RDONLY | os.O_NOFOLLOW | os.O_NONBLOCK), 'rb') as source:
        if attrs(os.fstat(source.fileno())) != signature:
            raise ValueError('source changed before capture')
        remaining = signature[2]
        with target.open('xb') as destination:
            while remaining:
                packet = source.read(min(131072, remaining))
                if not packet:
                    raise ValueError('source shrank during capture')
                destination.write(packet)
                remaining -= len(packet)
        if attrs(os.fstat(source.fileno())) != signature:
            raise ValueError('source changed during capture')


def inspect_path(path, category, budget, identity, trusted_pins):
    result = {'path': str(path), 'classification': category}
    if not path.exists() and not path.is_symlink():
        return result | {'state': 'missing_at_observation'}
    try:
        stamp = source_signature(path)
        size = sum(item[2] for item in stamp.values())
        if size > MAX_FILE or size > budget[0] or shutil.disk_usage('/var/tmp').free < size + 1024**3:
            return result | {'state': 'copy_limit_or_disk_reserve'}
        result['device_inode'] = list(stamp[''][:2])
        result['matches_recovery_admitted_identity'] = identity.get(str(path)) == result['device_inode'] if str(path) in identity else None
        manifest_path = path.parent / MANIFEST
        store_pin = trusted_pins.get(path)
        expected = store_pin
        if manifest_path.exists():
            manifest, raw_pin = read_json(manifest_path)
            authority_pin = trusted_pins.get(manifest_path)
            if authority_pin and authority_pin != raw_pin:
                raise ValueError('retained manifest differs from independent custody pin')
            result['archive'] = {'manifest': str(manifest_path), 'manifest_sha256': raw_pin,
                                 'format': manifest.get('format'), 'revision': manifest.get('revision'),
                                 'at': manifest.get('at'), 'boundary': manifest.get('boundary'),
                                 'manifest_matches_independent_pin': bool(authority_pin)}
            entries = manifest.get('files') if 'files' in manifest else manifest.get('sha256')
            file_pin = entries.get(path.name) if isinstance(entries, dict) else None
            if file_pin is not None:
                if not isinstance(file_pin, str) or not HEX.fullmatch(file_pin) or (store_pin and store_pin != file_pin):
                    raise ValueError('archive file pin conflicts with its custody record')
                expected = file_pin
            elif authority_pin:
                raise ValueError('the authenticated manifest does not inventory this copy')
        if expected and stamp.get('-wal', (0, 0, 0))[2]:
            raise ValueError('a detached archive with an unpinned WAL cannot be verified')
        with tempfile.TemporaryDirectory(prefix='phoenix-dec4-', dir='/var/tmp') as scratch:
            copy = Path(scratch) / 'ledger.sqlite'
            budget[0] -= size
            safe_copy(path, copy, stamp[''])
            if stamp.get('-wal', (0, 0, 0))[2]:
                safe_copy(Path(str(path) + '-wal'), Path(str(copy) + '-wal'), stamp['-wal'])
            if stamp != source_signature(path):
                raise ValueError('source changed during capture; rerun later')
            if expected and file_digest(copy) != expected:
                raise ValueError('archived file differs from its manifest or independent pin')
            result['copy_observed_at_utc'] = utc()
            result['store_pin_matched'] = bool(store_pin)
            return result | inspect_copy(copy)
    except (OSError, ValueError, TypeError, sqlite3.Error) as exc:
        return result | {'state': 'unknown', 'reason': str(exc)}


def extra_pins(path):
    if not path.exists() and not path.is_symlink():
        return {}, 'not_supplied'
    item = info(path)
    if item.st_uid != 0 or item.st_mode & 0o077 or item.st_size > 64 * 1024:
        raise ValueError('custody inventory must be root-owned and private')
    pins = {}
    for line in path.read_text().splitlines():
        if not line or line.startswith('#'):
            continue
        pin, file = line.split('\t', 1)
        target = Path(file)
        if not HEX.fullmatch(pin) or not target.is_absolute() or target in pins or len(pins) >= 96:
            raise ValueError('invalid optional custody inventory line')
        if target.name not in (MANIFEST, 'development.json') and target.suffix not in ('.db', '.sqlite', '.sqlite3'):
            raise ValueError('only exact SQLite files, custody manifests and development declarations are accepted')
        pins[target] = pin
    return pins, 'supplied'


def distributed_declaration(path, pins):
    if not path.exists() and not path.is_symlink():
        return {'state': 'missing_at_observation'}
    try:
        description, actual = read_json(path)
        file = info(path)
        if (not isinstance(description.get('development'), list) or description.get('source') != 'alpaca-iex-raw-v1'
                or description.get('version') != 'phoenix-distributed-admission/v1'
                or not isinstance(description.get('generation'), str) or not re.fullmatch('[0-9a-f]{32}', description['generation'])
                or type(description.get('after')) is not int or description['after'] < 0
                or file.st_uid != 0 or file.st_mode & 0o022):
            raise ValueError('invalid declaration scope, format, or write protection')
        if path in pins and pins[path] != actual:
            raise ValueError('declaration differs from independent custody pin')
        return {'state': 'present', 'sha256': actual, 'matches_independent_pin': path in pins,
                'names_target_day': DAY in description['development'],
                'source_generation': description['generation'], 'starting_offset': description['after']}
    except (OSError, ValueError, TypeError) as exc:
        return {'state': 'unknown', 'reason': str(exc)}


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument('host', choices=('vcn-trading', 'phoenix-rescue-v2'))
    args = parser.parse_args()
    if os.geteuid() != 0 or subprocess.check_output(['hostname', '-s'], text=True).strip() != args.host:
        raise SystemExit('Use the matching authenticated Oracle host and existing sudo authority.')
    os.nice(15)
    candidates = {Path(RESEARCH): 'managed_research_statistical_authority_candidate',
                  Path(SUPERVISOR): 'managed_supervisor_campaign_activation_authority_candidate',
                  Path(SHARED): 'pre_split_shared_lineage_candidate', Path(DIST): 'distributed_receiver_candidate'}
    roots = {'/var/backups/phoenix': 'managed_backup_restore_or_preserved_original',
             '/var/lib/phoenix/research/backups': 'managed_research_migration_copy',
             '/var/lib/phoenix/authorization/backups': 'managed_supervisor_migration_copy',
             '/var/lib/phoenix/state/backups': 'pre_split_migration_copy',
             '/srv/phoenix-dist/research/backups': 'distributed_research_backup_candidate'}
    if args.host == 'vcn-trading':
        candidates.update({Path('/home/ubuntu/pc_ai_trading/data/hourly-paper.sqlite'): 'legacy_checkout_store',
                           Path('/home/ubuntu/pc_ai_trading/data/memory.sqlite'): 'legacy_memory',
                           Path('/srv/phoenix-v2-lab/session/store/research.sqlite'): 'synthetic_lab',
                           Path('/srv/phoenix-v2-lab/equity-intake/research.sqlite'): 'isolated_equity_pilot',
                           Path('/srv/phoenix-v2-lab/retained-replay/research.sqlite'): 'isolated_replay_pilot'})
        roots.update({'/home/ubuntu/phoenix-audit-20261129-113233': 'detached_legacy_audit',
                      '/home/ubuntu/pc_ai_trading/data/backups': 'legacy_migration_copy'})
    else:
        roots['/home/opc/phoenix-research-2ab813f'] = 'prior_rescue_workspace_lineage_unverified'
    services, effective_paths = service_inventory(('phoenix-research.service', 'phoenix-supervise.service',
                                                    'phoenix-dist-research.service', 'phoenix-v21-lab.service'))
    for path, category in effective_paths.items():
        candidates.setdefault(path, category)
    gate, identity = {}, {}
    recovery = Path('/var/lib/phoenix/recovery/status.json')
    if recovery.exists():
        try:
            state, _ = read_json(recovery)
            gate = {key: state[key] for key in ('state', 'attempt', 'generation', 'admitted_revision', 'format',
                                               'terminal', 'terminal_pin', 'staging') if key in state}
            identity = state.get('files', {}) if gate.get('state') == 'ready' else {}
            for member in ('terminal', 'staging'):
                if isinstance(gate.get(member), str) and Path(gate[member]).is_absolute():
                    roots.setdefault(gate[member], 'path_named_by_recovery_gate')
        except (OSError, ValueError, TypeError) as exc:
            gate = {'state': 'unavailable', 'reason': str(exc)}
    try:
        pins, pin_state = extra_pins(Path('/root/phoenix-dec4-custody.tsv'))
    except (OSError, ValueError) as exc:
        pins, pin_state = {}, 'invalid: ' + str(exc)
    for path in pins:
        if path.name == MANIFEST:
            for member in ('research.sqlite', 'supervisor.sqlite', 'operational.sqlite'):
                sibling = path.parent / member
                if sibling.exists() or sibling.is_symlink():
                    candidates.setdefault(sibling, 'custodian_supplied_manifest_copy')
        elif path.name != 'development.json':
            candidates.setdefault(path, 'custodian_supplied_ledger_copy')
    root_results = {}
    for root, category in roots.items():
        try:
            pick = (lambda n: n in DBS or n.endswith(('.db', '.sqlite', '.sqlite3'))) if category == 'detached_legacy_audit' else (
                lambda n: n in DBS or '.pre-v' in n and n.endswith('.sqlite'))
            found = inventory(Path(root), 5, pick)
            root_results[root] = {'state': found['state'], 'matching_paths': len(found['matches'])}
            for path in found['matches']:
                candidates.setdefault(path, category)
        except (OSError, ValueError) as exc:
            root_results[root] = {'state': 'unavailable', 'reason': str(exc)}
    budget = [MAX_TOTAL]
    scans = [inspect_path(path, category, budget, identity, pins)
             for path, category in list(candidates.items())[:MAX_FILES]]
    print(json.dumps({'host': args.host, 'session': KEY, 'finished_at_utc': utc(),
                      'scope': 'independent per-file observations; no partition clearance decision',
                      'services': services, 'managed_recovery_metadata': gate, 'custody_pin_inventory': pin_state,
                      'distributed_declaration': distributed_declaration(Path('/etc/phoenix-dist-approvals/development.json'), pins),
                      'archive_roots': root_results, 'copies': scans, 'candidate_count': len(candidates),
                      'unscanned_candidates_by_limit': max(0, len(candidates) - len(scans))}, indent=2, sort_keys=True))


if __name__ == '__main__':
    main()
