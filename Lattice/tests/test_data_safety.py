"""Storage protection tests use temporary profiles and offline fixture data only."""
from contextlib import closing
from datetime import datetime, timedelta
import json
import os
from pathlib import Path
import shutil
import sqlite3
import subprocess
import sys
import tempfile
import threading
import unittest
from unittest.mock import patch

from data_safety import Backups, Gate, Location, MaintenanceBusy, atomic_json, database_check
from desk import Desk, Job
from storage import Store


class Locations(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.addCleanup(self.tmp.cleanup)
        self.standard = Path(self.tmp.name) / 'profile'

    def initialized(self):
        location = Location(standard=self.standard)
        self.addCleanup(location.close)
        desk = Desk(location.home)
        self.addCleanup(desk.close)
        location.commit()
        return location

    def test_default_is_independent_of_working_directory(self):
        previous = Path.cwd()
        try:
            os.chdir(self.tmp.name)
            first = self.initialized()
            first.close()
            os.chdir(previous)
            with closing(Location(standard=self.standard)) as again:
                self.assertEqual(again.home, self.standard)
                self.assertEqual(again.identity, first.identity)
        finally:
            os.chdir(previous)

    def test_empty_custom_requires_explicit_initialization(self):
        other = Path(self.tmp.name) / 'other'
        with self.assertRaisesRegex(ValueError, '--init-data'):
            Location(other, standard=self.standard)
        self.assertFalse(other.exists())
        with closing(Location(other, initialize=True, standard=self.standard)) as value:
            self.assertTrue(value.new)
            self.assertFalse(value.is_default)
        self.assertFalse(self.standard.with_name('profile-location.json').exists())

    def test_relative_custom_rejected(self):
        with self.assertRaisesRegex(ValueError, '绝对路径'):
            Location('relative', initialize=True, standard=self.standard)

    def test_custom_profile_does_not_replace_default(self):
        original = self.initialized()
        original.close()
        profile = original.profile.read_bytes()
        other = Path(self.tmp.name) / 'other'
        with closing(Location(other, initialize=True, standard=self.standard)) as value:
            desk = Desk(value.home)
            try:
                value.commit()
            finally:
                desk.close()
        self.assertEqual(original.profile.read_bytes(), profile)
        with closing(Location(standard=self.standard)) as value:
            self.assertEqual(value.home, original.home)

    def test_missing_registered_directory_is_never_reinitialized(self):
        value = self.initialized()
        value.close()
        shutil.rmtree(value.home)
        with self.assertRaisesRegex(ValueError, '原数据目录不可用'):
            Location(standard=self.standard)
        self.assertFalse(value.home.exists())

    def test_missing_one_database_is_rejected(self):
        value = self.initialized()
        value.close()
        (value.home / 'knowledge.sqlite3').unlink()
        with self.assertRaisesRegex(ValueError, '缺少一个数据库'):
            Location(standard=self.standard)
        self.assertFalse((value.home / 'knowledge.sqlite3').exists())

    def test_identity_mismatch_and_malformed_marker_rejected(self):
        value = self.initialized()
        value.close()
        marker = value.home / '.lattice-data.json'
        atomic_json(marker, dict(format=1, identity='another'))
        with self.assertRaisesRegex(ValueError, '身份'):
            Location(standard=self.standard)
        atomic_json(marker, [])
        with self.assertRaisesRegex(ValueError, '数据管理记录'):
            Location(standard=self.standard)

    def test_invalid_location_file_rejected(self):
        profile = self.standard.with_name('profile-location.json')
        atomic_json(profile, {})
        with self.assertRaisesRegex(ValueError, '位置记录无效'):
            Location(standard=self.standard)

    def test_single_instance_lock_and_release(self):
        value = self.initialized()
        with self.assertRaisesRegex(ValueError, '已有智枢服务运行'):
            Location(standard=self.standard)
        value.close()
        with closing(Location(standard=self.standard)):
            pass

    def test_os_releases_lock_after_process_termination(self):
        self.standard.mkdir()
        code = ('from data_safety import InstanceLock; from pathlib import Path; import sys,time; '
                'lock=InstanceLock(Path(sys.argv[1])); print("locked",flush=True); time.sleep(60)')
        child = subprocess.Popen([sys.executable, '-B', '-u', '-c', code, str(self.standard)],
                                 cwd=Path(__file__).resolve().parents[1], stdout=subprocess.PIPE,
                                 stderr=subprocess.PIPE, text=True)
        try:
            self.assertEqual(child.stdout.readline().strip(), 'locked')
            with self.assertRaisesRegex(ValueError, '已有智枢服务运行'):
                Location(standard=self.standard)
        finally:
            child.kill()
            child.communicate(timeout=10)
        with closing(Location(standard=self.standard)):
            pass


class StorageProtection(unittest.TestCase):
    def setUp(self):
        self.env = patch.dict(os.environ, LATTICE_EMBED_BASE_URL='', LATTICE_EMBED_MODEL='', LATTICE_EMBED_API_KEY='')
        self.env.start()
        self.addCleanup(self.env.stop)
        self.tmp = tempfile.TemporaryDirectory()
        self.addCleanup(self.tmp.cleanup)
        self.home = Path(self.tmp.name) / 'data'
        self.location = Location(standard=self.home)
        self.addCleanup(self.location.close)
        self.moment = datetime(2026, 12, 25, 10, 0, 0)
        self.backups = Backups(self.home, identity=self.location.identity, now=lambda: self.moment)
        self.desk = Desk(self.home, data_manager=self.backups)
        self.addCleanup(lambda: self.desk.close())
        self.addCleanup(lambda: self.backups.close())
        self.location.commit()

    def text(self, value):
        self.desk.call('preferences', dict(text=value))

    def current(self):
        return self.desk.call('preferences', {})['text']

    def test_backup_contains_two_valid_databases_and_managed_files(self):
        self.text('original')
        for relative, content in [('skills/review/SKILL.md', '# REVIEW'), ('mcp_packages/demo/server.py', 'pass')]:
            path = self.home / relative
            path.parent.mkdir(parents=True, exist_ok=True)
            path.write_text(content)
        (self.home / 'empty').mkdir()
        fingerprint = self.backups.fingerprint()
        item = self.backups.create()
        manifest = self.backups.validate(item['id'])
        data = self.backups.root / item['id'] / 'data'
        self.assertIn('skills/review/SKILL.md', manifest['files'])
        self.assertIn('mcp_packages/demo/server.py', manifest['files'])
        self.assertTrue((data / 'empty').is_dir())
        self.assertFalse((data / '.lattice.lock').exists())
        self.assertFalse((data / '.lattice-data.json').exists())
        self.assertFalse(list(data.glob('*-wal')))
        self.assertEqual(self.current(), 'original')
        self.assertEqual(self.backups.fingerprint(), fingerprint)
        self.assertEqual(self.backups.list()[0]['reason'], 'manual')

    def test_committed_wal_is_included(self):
        with closing(sqlite3.connect(self.home / 'desk.sqlite3')) as live:
            live.execute('PRAGMA journal_mode=WAL')
            live.execute('PRAGMA wal_autocheckpoint=0')
            live.execute("INSERT INTO messages(thread_id,body) VALUES ('wal-test','{\"text\":\"committed\"}')")
            live.commit()
            self.assertGreater((self.home / 'desk.sqlite3-wal').stat().st_size, 0)
            item = self.backups.create()
            with closing(sqlite3.connect(self.backups.root / item['id'] / 'data' / 'desk.sqlite3')) as copy:
                self.assertEqual(copy.execute("SELECT body FROM messages WHERE thread_id='wal-test'").fetchone()[0], '{"text":"committed"}')

    def test_restore_roundtrip_preserves_identity_and_current_safety_snapshot(self):
        self.text('saved')
        skill = self.home / 'skills' / 'sample' / 'SKILL.md'
        skill.parent.mkdir(parents=True)
        skill.write_text('SAVED')
        channel = self.desk.db.put('channel', dict(id='wechat', agent_id='', allowed=[]))
        backup = self.backups.create()
        self.text('newer')
        skill.write_text('NEWER')
        (self.home / 'new.txt').write_text('new')
        marker = (self.home / '.lattice-data.json').read_bytes()
        preview = self.backups.preview(backup['id'])
        result = self.backups.restore(backup['id'], preview['revision'], True)
        self.assertEqual(self.current(), 'saved')
        self.assertEqual(skill.read_text(), 'SAVED')
        self.assertFalse((self.home / 'new.txt').exists())
        self.assertEqual((self.home / '.lattice-data.json').read_bytes(), marker)
        self.assertEqual(self.desk.links._active, {})
        self.assertEqual(self.desk.db.get('channel', channel['id']), channel)
        safety = Store(self.backups.root / result['safety_id'] / 'data' / 'desk.sqlite3')
        self.assertEqual(safety.get('meta', 'preferences')['text'], 'newer')
        self.assertFalse(self.backups.journal.exists())

    def test_restore_requires_confirmation_and_fresh_preview(self):
        item = self.backups.create()
        with self.assertRaisesRegex(ValueError, '明确确认'):
            self.backups.restore(item['id'], '', False)
        preview = self.backups.preview(item['id'])
        self.text('changed')
        with self.assertRaisesRegex(ValueError, '已经改变'):
            self.backups.restore(item['id'], preview['revision'], True)
        self.assertEqual(len(self.backups.list()), 1)

    def test_restore_marks_unfinished_runs_interrupted_without_replaying(self):
        self.desk.db.put('chat_run', dict(id='unfinished', status='running', started=1))
        item = self.backups.create()
        with patch.object(self.desk, 'complete', side_effect=AssertionError('must not replay')):
            self.backups.restore(item['id'], self.backups.preview(item['id'])['revision'], True)
        self.assertEqual(self.desk.db.get('chat_run', 'unfinished')['status'], 'interrupted')

    def test_failed_install_rolls_back(self):
        self.text('saved')
        item = self.backups.create()
        self.text('current')
        install = self.backups._install
        calls = []
        def fail_once(ident):
            install(ident)
            calls.append(ident)
            if len(calls) == 1:
                raise OSError('fixture after replacement')
        with patch.object(self.backups, '_install', side_effect=fail_once):
            with self.assertRaisesRegex(ValueError, '已回退'):
                self.backups.restore(item['id'], self.backups.preview(item['id'])['revision'], True)
        self.assertEqual(self.current(), 'current')
        self.assertFalse(self.backups.journal.exists())

    def test_close_failure_also_uses_rollback(self):
        self.text('current')
        item = self.backups.create()
        close = self.desk._close_for_restore
        attempts = []
        def close_once():
            attempts.append(1)
            if len(attempts) == 1:
                raise OSError('fixture close')
            close()
        with patch.object(self.desk, '_close_for_restore', side_effect=close_once):
            with self.assertRaisesRegex(ValueError, '已回退'):
                self.backups.restore(item['id'], self.backups.preview(item['id'])['revision'], True)
        self.assertEqual(self.current(), 'current')

    def test_failed_rollback_blocks_further_operations_until_restart(self):
        self.text('current')
        item = self.backups.create()
        with patch.object(self.backups, '_install', side_effect=OSError('fixture disk failure')):
            with self.assertRaisesRegex(RuntimeError, '禁止数据操作'):
                self.backups.restore(item['id'], self.backups.preview(item['id'])['revision'], True)
        with self.assertRaisesRegex(MaintenanceBusy, '禁止数据操作'):
            self.desk.call('preferences', dict(text='unsafe'))
        self.assertTrue(self.backups.journal.exists())
        self.desk.close()
        restarted = Backups(self.home, identity=self.location.identity)
        restarted.before_open()
        self.assertTrue(restarted.recovered)
        self.assertFalse(restarted.journal.exists())
        self.assertEqual(Store(self.home / 'desk.sqlite3').get('meta', 'preferences')['text'], 'current')

    def test_startup_rolls_back_interrupted_restore_before_database_open(self):
        self.text('safe')
        item = self.backups.create()
        atomic_json(self.backups.journal, dict(format=1, home=str(self.home), safety_id=item['id']))
        self.desk.close()
        (self.home / 'knowledge.sqlite3').unlink()
        self.backups.before_open()
        self.assertTrue(self.backups.recovered)
        database_check(self.home / 'knowledge.sqlite3', 'knowledge.sqlite3')

    def test_offline_recovery_preserves_corrupt_originals(self):
        self.text('safe')
        item = self.backups.create()
        self.desk.close()
        for path in self.home.glob('*.sqlite3*'):
            path.unlink()
        (self.home / 'desk.sqlite3').write_bytes(b'BROKEN-DATABASE')
        result = self.backups.restore_offline(item['id'])
        self.assertEqual((Path(result['salvage']) / 'desk.sqlite3').read_bytes(), b'BROKEN-DATABASE')
        self.assertEqual(Store(self.home / 'desk.sqlite3').get('meta', 'preferences')['text'], 'safe')
        database_check(self.home / 'knowledge.sqlite3', 'knowledge.sqlite3')

    def test_existing_recovery_journal_is_resolved_before_new_offline_restore(self):
        self.text('safe')
        first = self.backups.create()
        self.text('second')
        second = self.backups.create()
        atomic_json(self.backups.journal, dict(format=1, home=str(self.home), safety_id=first['id']))
        self.backups.restore_offline(second['id'])
        self.assertEqual(self.current(), 'second')
        self.assertFalse(self.backups.journal.exists())

    def test_corruption_is_rejected_without_touching_current_data(self):
        self.text('current')
        item = self.backups.create()
        path = self.backups.root / item['id'] / 'data' / 'desk.sqlite3'
        with path.open('ab') as stream:
            stream.write(b'corruption')
        with self.assertRaisesRegex(ValueError, '校验失败'):
            self.backups.preview(item['id'])
        self.assertEqual(self.current(), 'current')
        self.assertFalse(self.backups.journal.exists())

    def test_invalid_ids_and_unlisted_files_rejected(self):
        for value in ['../', '', None, '20261225T000000000000-000000000000/..']:
            with self.assertRaises(ValueError):
                self.backups.validate(value)
        item = self.backups.create()
        (self.backups.root / item['id'] / 'data' / 'extra.txt').write_text('extra')
        with self.assertRaisesRegex(ValueError, '清单不一致'):
            self.backups.validate(item['id'])

    def test_symbolic_link_is_rejected(self):
        target = Path(self.tmp.name) / 'external'
        target.write_text('outside')
        link = self.home / 'link'
        try:
            link.symlink_to(target)
        except OSError:
            self.skipTest('Windows account cannot create symlinks')
        with self.assertRaisesRegex(ValueError, '包含链接'):
            self.backups.create()
        self.assertEqual(self.backups.list(), [])

    def test_busy_gate_and_background_jobs_defer_backups(self):
        with self.backups.gate.operation():
            with self.assertRaises(MaintenanceBusy):
                self.backups.create()
            self.assertFalse(self.backups.automatic())
        entered, release = threading.Event(), threading.Event()
        def pending(job):
            entered.set()
            release.wait(5)
        result = self.desk.start(pending)
        try:
            self.assertTrue(entered.wait(5))
            with self.assertRaises(MaintenanceBusy):
                self.backups.create()
        finally:
            release.set()
        for _ in range(100):
            if self.desk.jobs[result['id']].state != 'running':
                break
            threading.Event().wait(.01)

    def test_maintenance_rejects_new_requests_and_scan_defers_backup(self):
        with self.backups.gate.exclusive():
            with self.assertRaises(MaintenanceBusy):
                self.desk.call('state', {})
        self.desk.links._scan = object()
        try:
            self.assertFalse(self.backups.automatic())
        finally:
            self.desk.links._scan = None

    def test_automatic_schedule_change_detection_and_busy_delay(self):
        self.text('first')
        self.assertTrue(self.backups.automatic())
        self.text('second')
        self.assertFalse(self.backups.automatic())
        self.moment += timedelta(days=1)
        self.assertTrue(self.backups.automatic())
        self.moment += timedelta(days=1)
        self.assertFalse(self.backups.automatic())
        self.assertEqual(len(self.backups.list()), 2)

    def test_invalid_schedule_does_not_disable_future_backups(self):
        self.backups.state_path.write_text('[]')
        self.assertTrue(self.backups.automatic())
        self.assertFalse(self.backups.automatic())

    def test_backup_failure_preserves_source_and_does_not_publish_partial(self):
        self.text('unchanged')
        with patch('data_safety.shutil.copy2', side_effect=OSError('fixture full disk')):
            (self.home / 'file').write_text('value')
            self.assertFalse(self.backups.automatic())
        self.assertEqual(self.current(), 'unchanged')
        self.assertIn('自动备份失败', self.backups.status()['error'])
        self.assertFalse(self.backups.list())
        self.assertFalse(list(self.backups.root.glob('.partial-*')))
        self.assertFalse(self.backups.state_path.exists())

    def test_retention_keeps_seven_dates_four_weeks_and_manual(self):
        manual = self.backups.create()
        for day in range(40):
            self.moment = datetime(2026, 10, 1) + timedelta(days=day)
            self.text(str(day))
            self.assertTrue(self.backups.automatic())
        items = self.backups.list()
        automatic = [i for i in items if i['reason'] == 'automatic']
        dates = {datetime.fromisoformat(i['created']).date() for i in automatic}
        weeks = {datetime.fromisoformat(i['created']).isocalendar()[:2] for i in automatic}
        self.assertTrue({self.moment.date() - timedelta(days=i) for i in range(7)} <= dates)
        self.assertGreaterEqual(len(weeks), 4)
        self.assertLessEqual(len(automatic), 11)
        self.assertIn(manual['id'], {i['id'] for i in items})

    def test_update_snapshot_is_before_open_and_once_per_signature(self):
        self.text('before-update')
        self.backups.before_open()
        self.backups.before_open()
        self.assertEqual([i['reason'] for i in self.backups.list()], ['before-update'])
        atomic_json(self.backups.root / 'application.json', dict(signature='old'))
        self.backups.before_open()
        self.assertEqual(len(self.backups.list()), 2)

    def test_foreign_restore_journal_is_never_overwritten(self):
        item = self.backups.create()
        atomic_json(self.backups.journal, dict(format=1, home='other', safety_id=item['id']))
        original = self.backups.journal.read_bytes()
        with self.assertRaisesRegex(ValueError, '目录不匹配'):
            self.backups.restore_offline(item['id'])
        self.assertEqual(self.backups.journal.read_bytes(), original)


if __name__ == '__main__':
    unittest.main()
