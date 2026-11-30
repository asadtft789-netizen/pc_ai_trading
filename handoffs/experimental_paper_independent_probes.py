"""Fault injection at the real experimental consumer. All venue I/O is disposable."""
from datetime import timedelta
from decimal import Decimal
from hashlib import sha256
from io import BytesIO
import json
import os
from pathlib import Path
import subprocess
from tempfile import TemporaryDirectory
from types import SimpleNamespace
import unittest
from unittest.mock import patch
from urllib.parse import urlsplit

from experimental_paper_authority import ATTEMPT, PROFILE, derive_feature, validate_permit, verify_review
from experiment_store import read
from hourly_features import FEATURE_VERSION
from learning_loop import digest
import managed_recovery as managed
from paper_store import db, get, stamp
import recovery_admission
import recovery_cutover as recovery
from strategy_worker import FEATURES
import test_experimental_paper as fixtures
import test_managed_recovery as stores


class ExperimentalBoundary(unittest.TestCase):
    def setUp(self):
        self.venue = fixtures.ExperimentalPaper()
        self.addCleanup(self.venue.doCleanups)
        self.venue.setUp()

    def wire(self, check):
        def open_request(request, timeout):
            return check(self.venue.send, request, timeout)

        patchers = [patch(name, return_value=SimpleNamespace(open=open_request)) for name in (
            'paper_gateway.build_opener', 'experimental_paper_gateway.build_opener')]
        for patcher in patchers:
            self.enterContext(patcher)

    def state_exists(self, state):
        with db(self.venue.path) as c:
            return c.execute('SELECT 1 FROM intents WHERE state=?', (state,)).fetchone() is not None

    def revise_final_account(self, **updates):
        def account_change(send, request, timeout):
            response = send(request, timeout)
            if (request.method == 'GET' and urlsplit(request.full_url).path == '/v2/account'
                    and self.state_exists('dispatching')):
                payload = json.loads(response.read())
                response = BytesIO(json.dumps(payload | updates).encode())
            return response

        self.wire(account_change)

    def test_last_account_snapshot_daily_loss_refuses_new_entry(self):
        self.revise_final_account(equity='99.49', cash='99.49', buying_power='99.49')
        self.venue.executor.sync_positions()
        self.assertEqual(self.venue.mutations(), [], 'a $0.51 post-reservation loss must block dispatch')
        with db(self.venue.path) as c:
            self.assertEqual(get(c, 'daily_halt_utc'), self.venue.at.date().isoformat())

    def test_last_account_snapshot_funds_refuse_new_entry(self):
        self.revise_final_account(cash='0.75', buying_power='0.75')
        self.venue.executor.sync_positions()
        self.assertEqual(self.venue.mutations(), [], 'the latest available cash is below the $1 reservation')

    def test_foreign_account_during_last_read_refuses_the_original_reservation(self):
        self.revise_final_account(id='fixture-foreign-final-account')
        f = self.venue
        f.executor.sync_positions()
        self.assertEqual(f.mutations(), [])
        with db(f.path) as c:
            self.assertIsNotNone(read(c, ATTEMPT, f.executor._session_identity(f.p)))

    def test_feature_evaluator_freezes_scope_source_and_boolean_target(self):
        f = self.venue
        body = {'permit': digest(f.p), 'symbol': 'AAPL', 'source': f.p['collector']['source'],
                'generation': f.p['collector']['generation'], 'version': FEATURE_VERSION,
                'original': 'a' * 64, 'interval_start': stamp(f.cut - timedelta(hours=1)),
                'interval_end': stamp(f.cut), 'published_at': stamp(f.cut + timedelta(seconds=1)),
                'decided_at': stamp(f.cut + timedelta(seconds=2)), 'atr': '1',
                'flags': {name: name == 'trend' for name in FEATURES}}
        self.assertEqual(derive_feature(body, digest(body), 'AAPL', f.p)['target'], 0)
        body['flags']['momentum'] = True
        self.assertEqual(derive_feature(body, digest(body), 'AAPL', f.p)['target'], 1)
        for field, altered in (('generation', '0' * 32), ('source', 'alpaca-sip-raw-v1'),
                               ('permit', 'f' * 64), ('symbol', 'MSFT'), ('target', 1)):
            mutated = body | {field: altered}
            with self.subTest(field=field), self.assertRaises(ValueError):
                derive_feature(mutated, digest(mutated), 'AAPL', f.p)

    def test_rotated_permit_does_not_extend_expired_order_lineage(self):
        f = self.venue
        f.p['ends_at'] = f.p['expires_at'] = '2025-11-28T15:30:06Z'
        self.assertEqual(f.executor.sync_positions(), 'entry_acknowledged')
        buy, = f.orders
        f.at += timedelta(seconds=1)
        f.fill(buy, '.003', '100')
        f.at += timedelta(seconds=1)  # A current mark exists at the fill time.
        f.p = f.p | {'ends_at': '2025-11-28T17:55:00Z', 'expires_at': '2025-11-28T18:00:00Z'}
        criteria, pin = f.qualification()
        validate_permit(f.p, criteria, pin)
        outcome = f.executor.sync_positions()
        self.assertEqual(f.mutations(), ['POST', 'DELETE', 'POST'], outcome)
        sold, = [order['qty'] for order in f.orders.values() if order['side'] == 'sell']
        self.assertEqual(Decimal(sold), Decimal('.005'))

    def test_known_unsent_cancel_can_be_revalidated_without_blind_retry(self):
        f = self.venue
        self.assertEqual(f.executor.sync_positions(), 'entry_acknowledged')
        buy, = f.orders
        f.at += timedelta(seconds=1)
        f.fill(buy, '.003', '100')
        f.revoked = True
        loss = True

        def fail_before_cancel(send, request, timeout):
            if (loss and request.method == 'GET' and urlsplit(request.full_url).path == '/v2/account'
                    and self.state_exists('cancel_requested')):
                raise TimeoutError('fixture: account GET failed, cancel was never sent')
            return send(request, timeout)

        self.wire(fail_before_cancel)
        self.assertEqual(f.executor.sync_positions(), 'unresolved_cancel_or_fill_race')
        self.assertEqual(f.mutations(), ['POST'])
        loss = False
        f.at += timedelta(seconds=1)
        outcome = f.executor.sync_positions()
        self.assertEqual(f.mutations(), ['POST', 'DELETE', 'POST'], outcome)

    def test_cancel_acknowledgement_loss_reconciles_original_order_without_repeat(self):
        f = self.venue
        self.assertEqual(f.executor.sync_positions(), 'entry_acknowledged')
        buy, = f.orders
        f.at += timedelta(seconds=1)
        f.fill(buy, '.003', '100')
        f.revoked = True

        def lose_acknowledgement(send, request, timeout):
            response = send(request, timeout)
            if request.method == 'DELETE':
                raise TimeoutError('fixture: venue received cancel and added a late fill')
            return response

        self.wire(lose_acknowledgement)
        self.assertEqual(f.executor.sync_positions(), 'unresolved_cancel_or_fill_race')
        self.assertEqual(f.mutations(), ['POST', 'DELETE'])
        f.at += timedelta(seconds=1)
        self.assertEqual(f.executor.sync_positions(), 'reduction_acknowledged')
        self.assertEqual(f.mutations(), ['POST', 'DELETE', 'POST'])
        sell, = [order for order in f.orders.values() if order['side'] == 'sell']
        self.assertEqual(Decimal(sell['qty']), Decimal('.005'))
        with db(f.path) as c:
            status = json.loads(get(c, 'experimental_paper_status'))
        self.assertEqual((status['protection'], status['exposure'], status['broker_protection_confirmed']),
                         ('software_managed', 'possible_or_open', False))

    def test_expiry_during_final_open_order_read_blocks_wire_but_consumes_attempt(self):
        f = self.venue
        f.p['ends_at'] = f.p['expires_at'] = '2025-11-28T15:30:06Z'
        crossed = False

        def cross_expiry(send, request, timeout):
            nonlocal crossed
            response = send(request, timeout)
            if (not crossed and request.method == 'GET' and urlsplit(request.full_url).path == '/v2/orders'
                    and self.state_exists('dispatching')):
                f.at += timedelta(seconds=1)
                crossed = True
            return response

        self.wire(cross_expiry)
        f.executor.sync_positions()
        self.assertTrue(crossed)
        self.assertEqual(f.mutations(), [])
        with db(f.path) as c:
            self.assertIsNotNone(read(c, ATTEMPT, f.executor._session_identity(f.p)))
        f.p = f.p | {'ends_at': '2025-11-28T17:55:00Z', 'expires_at': '2025-11-28T18:00:00Z'}
        self.assertEqual(f.executor.sync_positions(), 'experimental_session_attempt_consumed')
        self.assertEqual(f.mutations(), [])


class RecoveryBoundary(unittest.TestCase):
    def setUp(self):
        self.state = f = stores.ManagedRecovery()
        self.addCleanup(f.doCleanups)
        f.setUp()
        self.terminal_pin = f.seal(f.plan())
        manifest = managed.load_archive(f.terminal, self.terminal_pin)
        schemas = manifest['state']['core']['schemas'] | manifest['state']['extra_schemas']
        self.compatibility = f.root / 'reviewed-compatibility.json'
        self.accepted = dict(attempt=manifest['attempt'], revision='b' * 40, rollback_revision='a' * 40,
                             forward=schemas, rollback=schemas)
        original = json.dumps(self.accepted).encode()
        self.compatibility.write_bytes(original)
        self.arguments = (f.case.control, f.stores, f.feed.inbox, f.terminal, self.terminal_pin,
                          self.compatibility, sha256(original).hexdigest())

    def test_finish_parses_the_same_compatibility_bytes_as_the_independent_pin(self):
        f = self.state
        managed.admit_surviving(*self.arguments)
        f.case.completed_fence_advance()
        alternate = self.compatibility.with_suffix('.new')
        alternate.write_text(json.dumps(self.accepted | {'revision': 'c' * 40}))
        file_digest = managed.digest
        changed = False

        def swap_after_read(path):
            nonlocal changed
            result = file_digest(path)
            if path == self.compatibility and not changed:
                alternate.replace(self.compatibility)
                changed = True
            return result

        with patch('managed_recovery.digest', side_effect=swap_after_read):
            try:
                managed.admit_surviving(*self.arguments, finish=True)
            except ValueError:
                f.case.assert_blocked()
                return
        gate = recovery.status(f.case.control)
        self.assertEqual((gate['state'], gate['admitted_revision']), ('ready', self.accepted['revision']))

    def test_fence_advance_never_mutates_a_replaced_original(self):
        f = self.state
        isolated = f.root / 'isolated'
        managed.restore_isolated(f.case.control, f.terminal, isolated, self.terminal_pin)
        managed.admit_surviving(*self.arguments)
        original = f.case.supervisor.with_suffix('.retained')
        f.case.supervisor.replace(original)
        (isolated / 'supervisor.sqlite').replace(f.case.supervisor)
        with patch('supervisor_fence.fence_root', return_value=f.case.registry.parent):
            with self.assertRaises(ValueError):
                recovery.advance_fence(f.case.control, f.case.supervisor, 'fixture-account')
        with db(f.case.supervisor) as c:
            self.assertEqual(get(c, 'writer_generation'), '1')
        f.case.assert_blocked()

    def test_installed_lease_rejects_isolated_copy_and_wrong_release(self):
        f = self.state
        isolated = f.root / 'isolated'
        managed.restore_isolated(f.case.control, f.terminal, isolated, self.terminal_pin)
        f.case.assert_blocked()
        managed.admit_surviving(*self.arguments)
        f.case.completed_fence_advance()
        managed.admit_surviving(*self.arguments, finish=True)
        installed = recovery.status(f.case.control)
        self.assertEqual(installed['generation'], 2)
        with recovery.open_lease(f.case.control, exclusive=False) as lease, \
                patch.object(recovery_admission, 'CONTROL', f.case.control), \
                patch.object(recovery_admission, 'PRIVATE', (f.case.supervisor.parent, isolated)), \
                patch.dict(os.environ, {'PHOENIX_RECOVERY_LEASE_FD': str(lease.fileno()),
                                        'PHOENIX_RECOVERY_ATTEMPT': installed['attempt'],
                                        'PHOENIX_RECOVERY_GENERATION': '2',
                                        'PHOENIX_REVISION': self.accepted['revision']}):
            recovery_admission.require_installed_writer(f.case.supervisor)
            with self.assertRaises(PermissionError):
                recovery_admission.require_installed_writer(isolated / 'supervisor.sqlite')
            with patch.dict(os.environ, {'PHOENIX_REVISION': self.accepted['rollback_revision']}), \
                    self.assertRaises(PermissionError):
                recovery_admission.require_installed_writer(f.case.supervisor)


class SignatureBoundary(unittest.TestCase):
    def test_real_openssh_verifier_checks_principal_namespace_and_exact_payload(self):
        root = Path(self.enterContext(TemporaryDirectory()))
        command = '/usr/bin/ssh-keygen'
        fixture_key = root / 'ephemeral-test-key'
        subprocess.run([command, '-q', '-t', 'ed25519', '-N', '', '-f', str(fixture_key)], check=True)
        revision = 'e' * 40
        doc = root / 'fixture-review.json'
        payload = json.dumps(dict(profile=PROFILE, revision=revision, reviewer='Agent 4', decision='pass')).encode()
        doc.write_bytes(payload)
        pub = fixture_key.with_suffix('.pub').read_bytes()
        signature_file = doc.with_suffix('.json.sig')

        def sign(namespace):
            signature_file.unlink(missing_ok=True)
            subprocess.run([command, '-Y', 'sign', '-f', str(fixture_key), '-n', namespace, str(doc)],
                           check=True, capture_output=True)
            return signature_file.read_bytes()

        allowed = b'phoenix-agent-4 ' + pub
        signature = sign('phoenix-experimental-paper')
        verify_review(payload, signature, allowed, revision)
        for raw, signed, authority in ((payload, signature, b'other-principal ' + pub),
                                        (payload, sign('unrelated-fixture-domain'), allowed),
                                        (payload + b'\n', signature, allowed)):
            with self.subTest(), self.assertRaisesRegex(ValueError, 'signature is unverified'):
                verify_review(raw, signed, authority, revision)


if __name__ == '__main__':
    unittest.main()
