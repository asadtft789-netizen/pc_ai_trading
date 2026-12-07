"""Disposable reproductions of the V2.5 staging, freshness and terminal audit failures."""
from contextlib import nullcontext
from hashlib import sha256
from io import BytesIO
import json
import os
from pathlib import Path
import re
import shlex
import sqlite3
import subprocess
import tarfile
from tempfile import TemporaryDirectory
import unittest
from unittest.mock import patch

import history_archive as archive
import history_alpha as prospective
import history_discovery as engine
import history_owner_integrity as integrity
import history_owner_research as owner
from history_inputs import digest, encode

ROOT = Path(__file__).resolve().parent


class StagingAuditCases(unittest.TestCase):
    def test_marker_cannot_authorize_incomplete_or_modified_existing_release(self):
        bootstrap = (ROOT/'deploy/phoenix/history/termux-install.sh').read_text()
        remote = bootstrap.split("remote=$(cat <<'REMOTE'\n", 1)[1].split('\nREMOTE\n', 1)[0]
        names = re.search(r'history_\{([^}]+)\}\.py', remote)[1].split(',')
        with TemporaryDirectory() as temp:
            root = Path(temp)
            staging, marker = root/'releases', root/'executed'
            staging.mkdir(mode=0o755)
            staging.chmod(0o755)
            remote = remote.replace('/opt/phoenix-history-sandbox', str(staging)).replace(
                '/run/lock/phoenix-history-install.lock', str(root/'lock')).replace('-o root -g root ', '').replace(
                '0:0:755', f'{os.getuid()}:{os.getgid()}:755').replace('0:0:644:1', f'{os.getuid()}:{os.getgid()}:644:1')
            files = {f'history_{name}.py': b'# stub\n' for name in names}
            files.update({f'deploy/phoenix/history/{name}': b'# fixture\n' for name in
                          ('phoenix-history-sandbox.service', 'phoenix-history-sandbox.timer', 'phoenix-history-forward.service',
                           'phoenix-history-forward.timer', 'phoenix-history-forward.path')})
            files['deploy/phoenix/history/server-install.sh'] = f'printf trusted > {shlex.quote(str(marker))}\n'.encode()
            packet = root/'release.tgz'
            with tarfile.open(packet, 'w:gz') as packaged:
                for name, data in files.items():
                    member = tarfile.TarInfo('fixture/'+name)
                    member.size = len(data)
                    packaged.addfile(member, BytesIO(data))
            rev, raw = 'a'*40, packet.read_bytes()
            pin = sha256(raw).hexdigest()
            app = staging/rev
            app.mkdir(mode=0o755)
            app.chmod(0o755)
            (app/'archive.sha256').write_text(pin+'\n')
            script = app/'server-install.sh'
            script.write_text(f'printf altered > {shlex.quote(str(marker))}\n')

            def run():
                return subprocess.run(['bash', '-c', remote, 'audit', rev, pin, 'auto'],
                                      input=raw, capture_output=True)

            self.assertNotEqual(run().returncode, 0)
            self.assertFalse(marker.exists())
            for p in app.iterdir():
                p.unlink()
            app.rmdir()
            installed = run()
            self.assertEqual(installed.returncode, 0, installed.stderr)
            self.assertEqual(marker.read_text(), 'trusted')
            marker.unlink()
            resumed = run()
            self.assertEqual(resumed.returncode, 0, resumed.stderr)
            marker.unlink()
            script.write_text(f'printf altered > {shlex.quote(str(marker))}\n')
            self.assertNotEqual(run().returncode, 0)
            self.assertFalse(marker.exists())


class CampaignAuditCases(unittest.TestCase):
    def test_interrupted_zero_finalist_stop_always_inherits_failure_memory(self):
        with TemporaryDirectory() as temp:
            root = Path(temp)
            registry, calendar = root/'owner.sqlite', root/'prospective.sqlite'
            with prospective.store(calendar, create=True):
                pass
            witness_dir, retained = root/'app-witness', root/'offsite'
            witness_dir.mkdir()
            retained.mkdir()
            site = dict(registry_id='a'*64, prospective_registry=str(calendar), owner='audit',
                        prospective_identity=[calendar.stat().st_dev, calendar.stat().st_ino])
            witness = integrity.Witness(witness_dir, site['registry_id'], b'z'*32, retained=retained)
            plan = archive.proposed(archive._day('2018-07-01'), calendar, [], 'audit',
                                    'written_data_grant', 'b'*64, 'c'*64)
            review = {'review': {'plan': plan}}
            dataset, campaign, runtime = digest(review), 'audit-campaign', {'stamp': 'fixture'}
            with engine.store(registry, create=True) as c:
                integrity.install(c, site['registry_id'])
                with c:
                    c.execute('INSERT INTO datasets VALUES(?,?,?,?,?,?)',
                              (dataset, plan['start'], plan['stop'], encode(review), *site['prospective_identity']))
                    c.execute('INSERT INTO imports VALUES(?,?)', (dataset, '{}'))
                    c.execute('INSERT INTO runtime_receipts VALUES(?,?)', (digest(runtime), encode(runtime)))
                    c.execute('INSERT INTO campaigns VALUES(?,?,?,?,?)', (campaign, dataset, 1, 1, digest(runtime)))
                    c.execute('INSERT INTO campaign_context VALUES(?,?,?)', (campaign, digest(runtime), '{"priority":[]}'))
                    c.execute('INSERT INTO batches VALUES(?,?)', (campaign, 1))
                    c.execute('INSERT INTO hypotheses VALUES(?,?,?,?,?,?,?)',
                              ('hypo', campaign, 1, 1, '[["momentum","high",60]]', 'fixture', None))
                    c.execute('INSERT INTO screens VALUES(?,?,?,?,?,?,?)',
                              ('hypo', campaign, 'pin', None, 'weak', None, '{}'))
                witness.genesis(integrity.projection(c))
                old_registry = root/'stopped-without-learning.sqlite'
                with sqlite3.connect(old_registry) as snapshot:
                    c.backup(snapshot)
            old_append = witness._append
            def interrupt(sequence, kind, **fields):
                if kind == 'head':
                    # Reproduce a torn pending write before the real terminal filename is published.
                    (retained/'.publish-audit').write_text('{"body":')
                    raise OSError('interrupted terminal publication')
                return old_append(sequence, kind, **fields)

            with patch.object(owner, 'REGISTRY', registry), patch.object(owner, '_locks', side_effect=lambda _: nullcontext()), patch.object(
                    owner, '_open_release'), patch.object(integrity, 'runtime', return_value=runtime):
                with patch.object(witness, '_append', side_effect=interrupt):
                    with self.assertRaisesRegex(OSError, 'terminal publication'):
                        owner.work(site, b'', witness)
                self.assertFalse((retained/'000000000001.head.json').exists())
                with engine.store(registry, read_only=True) as c:
                    self.assertEqual(c.execute('SELECT count(*) FROM stops').fetchone()[0], 1)
                    self.assertEqual(c.execute('SELECT count(*) FROM learning').fetchone()[0], 1)
                self.assertEqual(owner.work(site, b'', witness)['state'], 'idle')
                with engine.store(registry, read_only=True) as c:
                    receipt = json.loads(c.execute('SELECT body FROM learning').fetchone()[0])
                    self.assertEqual(receipt['terminal']['finalists'], 0)
                    self.assertEqual(receipt['terminal']['reason'], 'hypothesis_budget_exhausted')
                    self.assertEqual(owner._learning_for(c, plan['stop'])['prior_campaigns'], [campaign])
                    self.assertEqual(witness.head()['sequence'], 1)
            repair_anchor = root/'repair-anchor'
            repair_anchor.mkdir()
            repairing = integrity.Witness(witness_dir, site['registry_id'], b'z'*32, retained=repair_anchor)
            with engine.store(old_registry) as c, c:
                c.execute('INSERT INTO slates VALUES(?,?,?)', (campaign, 'screen_evidence_plateau', 0))
                c.execute('INSERT INTO stops VALUES(?,?)', (campaign, 'screen_evidence_plateau'))
            with engine.store(old_registry, read_only=True) as c:
                repairing.genesis(integrity.projection(c))
                with self.assertRaisesRegex(integrity.Hold, 'terminal learning'):
                    owner._learning_for(c, plan['stop'])
            with patch.object(owner, 'REGISTRY', old_registry), patch.object(owner, '_locks', side_effect=lambda _: nullcontext()), patch.object(owner, '_open_release'):
                self.assertEqual(owner.work(site, b'', repairing)['state'], 'terminal_learning_recovered')
                self.assertEqual(owner.work(site, b'', repairing)['state'], 'idle')
            with engine.store(old_registry, read_only=True) as c:
                self.assertEqual(owner._learning_for(c, plan['stop'])['prior_campaigns'], [campaign])
                self.assertTrue(json.loads(c.execute('SELECT body FROM learning').fetchone()[0])['terminal']['recovered_from_existing_stop'])
