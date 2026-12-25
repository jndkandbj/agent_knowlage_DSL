"""Pinned local storage, consistent SQLite snapshots and recoverable restoration."""
from contextlib import closing, contextmanager
from datetime import datetime
import hashlib
import json
import os
from pathlib import Path
import re
import shutil
import sqlite3
import sys
import threading
import time
import uuid

DATABASES = ('desk.sqlite3', 'knowledge.sqlite3')
INTERNAL = {'.lattice-data.json', '.lattice.lock'}
SIDECARS = {name + suffix for name in DATABASES for suffix in ('-wal', '-shm', '-journal')}
BACKUP_ID = re.compile(r'\d{8}T\d{12}-[a-f0-9]{12}\Z')


def atomic_json(path, value):
    path = Path(path)
    temporary = path.with_name(path.name + '.' + uuid.uuid4().hex + '.tmp')
    try:
        with temporary.open('x', encoding='utf-8') as stream:
            json.dump(value, stream, ensure_ascii=False, indent=2, allow_nan=False)
            stream.flush()
            os.fsync(stream.fileno())
        os.replace(temporary, path)
    finally:
        temporary.unlink(missing_ok=True)


def read_json(path):
    with Path(path).open(encoding='utf-8') as stream:
        return json.load(stream)


def metadata(path):
    try:
        value = read_json(path)
        if not isinstance(value, dict):
            raise ValueError('内容必须是 JSON 对象')
        return value
    except (OSError, ValueError) as exc:
        raise ValueError(f'无法读取数据管理记录 {Path(path).name}。{exc}') from None


def default_home():
    return Path(os.environ.get('LOCALAPPDATA', Path.home())) / 'LatticeDesk'


def linked(path):
    return path.is_symlink() or (hasattr(path, 'is_junction') and path.is_junction())


def database_check(path, name):
    try:
        with closing(sqlite3.connect(path.resolve().as_uri() + '?mode=ro', uri=True, timeout=10)) as db:
            if db.execute('PRAGMA quick_check').fetchall() != [('ok',)]:
                raise ValueError('数据库完整性检查未通过')
            tables = {r[0] for r in db.execute("SELECT name FROM sqlite_master WHERE type='table'")}
            required = {'records', 'messages'} if name == 'desk.sqlite3' else {'bases', 'documents', 'pages'}
            if not required <= tables:
                raise ValueError('数据库缺少必要数据表')
    except (sqlite3.Error, OSError, ValueError) as exc:
        raise ValueError(f'{name} 无法通过检查，请保留原文件并从有效备份恢复。{exc}') from None


class InstanceLock:
    """The OS releases this lock on normal exit and process termination."""
    def __init__(self, home):
        self.stream = (home / '.lattice.lock').open('a+b')
        self.stream.seek(0, 2)
        if not self.stream.tell():
            self.stream.write(b'0')
            self.stream.flush()
        self.stream.seek(0)
        try:
            if os.name == 'nt':
                import msvcrt
                msvcrt.locking(self.stream.fileno(), msvcrt.LK_NBLCK, 1)
            else:
                import fcntl
                fcntl.flock(self.stream, fcntl.LOCK_EX | fcntl.LOCK_NB)
        except OSError:
            self.stream.close()
            raise ValueError('该数据目录已有智枢服务运行，请使用已打开的网页或先停止原服务') from None

    def close(self):
        if not self.stream.closed:
            self.stream.close()


class Location:
    """Custom --data never changes the normal user's pinned profile."""
    def __init__(self, requested=None, *, initialize=False, standard=None, recovery=False):
        standard = Path(standard) if standard is not None else default_home()
        standard = standard.expanduser().resolve()
        self.profile = standard.with_name(standard.name + '-location.json')
        profile = metadata(self.profile) if self.profile.exists() else None
        if profile is not None and (profile.get('format') != 1
                        or not isinstance(profile.get('data_dir'), str)
                        or not Path(profile['data_dir']).is_absolute() or not profile.get('identity')):
            raise ValueError('数据位置记录无效，请保留该记录并检查原数据位置')
        pinned = Path(profile['data_dir']).resolve() if profile else standard
        raw = Path(requested).expanduser() if requested is not None else pinned
        if requested is not None and not raw.is_absolute():
            raise ValueError('--data 必须使用绝对路径，避免工作目录变化造成数据混用')
        self.home = raw.resolve()
        self.is_default = self.home == pinned
        self.instance = None
        self.new = False
        self.identity = ''
        if profile and self.is_default:
            marker = self.home / '.lattice-data.json'
            if (not self.home.is_dir() or not marker.is_file()) and not recovery:
                raise ValueError(f'原数据目录不可用，已停止启动以避免创建空数据。请检查 {self.home}')
            if marker.is_file() and metadata(marker).get('identity') != profile['identity']:
                raise ValueError('数据目录身份与位置记录不符，已停止启动')
        recovery_journal = self.home.with_name(self.home.name + '-backups') / 'restore-journal.json'
        restoring = recovery_journal.is_file() or recovery
        present = [(self.home / name).is_file() for name in DATABASES]
        if any(present) and not all(present) and not restoring:
            raise ValueError('数据目录缺少一个数据库，已停止启动。请保留现有文件并从完整备份恢复')
        if not any(present) and not restoring:
            existing = [p for p in self.home.iterdir() if p.name not in INTERNAL] if self.home.is_dir() else []
            if profile and self.is_default or existing:
                raise ValueError('原数据目录缺少数据库，已停止启动以避免覆盖或生成示例数据')
            if requested is not None and not initialize:
                raise ValueError('指定目录没有现有数据库。若确实要创建全新工作区，请增加 --init-data')
            self.new = True
        self.home.mkdir(parents=True, exist_ok=True)
        try:
            self.instance = InstanceLock(self.home)
            marker = self.home / '.lattice-data.json'
            record = metadata(marker) if marker.exists() else {}
            if marker.exists() and (record.get('format') != 1 or not isinstance(record.get('identity'), str)
                           or not record['identity']):
                raise ValueError('数据目录身份记录无效，请保留原文件并检查')
            self.identity = record.get('identity') or (profile['identity'] if profile and self.is_default else uuid.uuid4().hex)
        except Exception:
            self.close()
            raise

    def commit(self):
        """Publish identity only after both databases have successfully opened."""
        for name in DATABASES:
            database_check(self.home / name, name)
        marker = self.home / '.lattice-data.json'
        if not marker.exists():
            atomic_json(marker, dict(format=1, identity=self.identity))
        if self.is_default and not self.profile.exists():
            atomic_json(self.profile, dict(format=1, data_dir=str(self.home), identity=self.identity))

    def close(self):
        if self.instance:
            self.instance.close()


class MaintenanceBusy(ValueError):
    pass


class Gate:
    def __init__(self):
        self.lock = threading.RLock()
        self.local = threading.local()
        self.active = 0
        self.maintenance = False
        self.failure = ''

    def block(self, reason):
        with self.lock:
            self.failure = reason

    @contextmanager
    def operation(self):
        depth = getattr(self.local, 'depth', 0)
        with self.lock:
            if not depth:
                if self.failure:
                    raise MaintenanceBusy(self.failure)
                if self.maintenance:
                    raise MaintenanceBusy('正在备份或恢复数据，请稍后再操作')
                self.active += 1
            self.local.depth = depth + 1
        try:
            yield
        finally:
            with self.lock:
                self.local.depth -= 1
                if not depth:
                    self.active -= 1

    @contextmanager
    def exclusive(self, idle=lambda: True):
        with self.lock:
            if self.failure:
                raise MaintenanceBusy(self.failure)
            if self.maintenance or self.active or not idle():
                raise MaintenanceBusy('有任务或数据操作正在运行，请等待完成后再备份或恢复')
            self.maintenance = True
        try:
            yield
        finally:
            with self.lock:
                self.maintenance = False


def managed_activity(fn):
    from functools import wraps
    @wraps(fn)
    def wrapped(self, *args, **kwargs):
        with self.data_gate.operation():
            return fn(self, *args, **kwargs)
    return wrapped


def sha256(path):
    digest = hashlib.sha256()
    with path.open('rb') as stream:
        for chunk in iter(lambda: stream.read(1024 * 1024), b''):
            digest.update(chunk)
    return digest.hexdigest()


def safe_files(root, *, sidecars=False):
    """Refuse links and special files rather than reading beyond managed storage."""
    result = []
    def fail(error):
        raise error
    for directory, folders, files in os.walk(root, followlinks=False, onerror=fail):
        for name in folders + files:
            item = Path(directory) / name
            relative = item.relative_to(root)
            if linked(item):
                raise ValueError(f'数据目录包含链接，无法生成完整备份。请检查 {relative}')
            if item.is_file() and relative.parts[0] not in INTERNAL:
                if sidecars or len(relative.parts) != 1 or name not in SIDECARS:
                    result.append(item)
            elif not item.is_file() and not item.is_dir():
                raise ValueError(f'数据目录包含不支持的文件类型。请检查 {relative}')
    return sorted(result)


class Backups:
    def __init__(self, home, *, identity='', gate=None, root=None, now=None):
        self.home = Path(home).resolve()
        raw_root = Path(root) if root else self.home.with_name(self.home.name + '-backups')
        if linked(raw_root):
            raise ValueError('备份目录不能是链接')
        self.root = raw_root.resolve()
        if self.root == self.home or self.root.is_relative_to(self.home) or self.home.is_relative_to(self.root):
            raise ValueError('备份目录必须独立于数据目录')
        if linked(self.root):
            raise ValueError('备份目录不能是链接')
        self.root.mkdir(parents=True, exist_ok=True)
        self.identity = identity
        self.gate = gate or Gate()
        self.now = now or datetime.now
        self.desk = None
        self.last_error = ''
        self.stop = threading.Event()
        self.thread = None
        self.state_path = self.root / 'schedule.json'
        self.journal = self.root / 'restore-journal.json'
        self.recovered = False

    def bind(self, desk):
        self.desk = desk

    def idle(self):
        if self.desk is None:
            return True
        with self.desk.lock:
            return not (any(j.state == 'running' for j in self.desk.jobs.values())
                        or self.desk.active_threads or self.desk.running_flows or self.desk.links._scan)

    def fingerprint(self):
        digest = hashlib.sha256()
        for path in safe_files(self.home, sidecars=True):
            if path.name.endswith('-shm') and path.name in SIDECARS:
                continue
            digest.update(path.relative_to(self.home).as_posix().encode())
            digest.update(sha256(path).encode())
        return digest.hexdigest()

    def _folder(self, ident):
        if not isinstance(ident, str) or not BACKUP_ID.fullmatch(ident):
            raise ValueError('备份编号无效')
        folder = self.root / ident
        if linked(folder) or not folder.is_dir():
            raise ValueError('备份不存在或目录无效')
        return folder

    def _manifest(self, ident):
        folder = self._folder(ident)
        if linked(folder / 'manifest.json'):
            raise ValueError('备份清单不能是链接')
        manifest = metadata(folder / 'manifest.json')
        if (not isinstance(manifest, dict) or manifest.get('format') != 1
                or manifest.get('id') != ident or not isinstance(manifest.get('files'), dict)
                or not set(DATABASES) <= set(manifest['files'])):
            raise ValueError('备份清单格式无效')
        return manifest

    def validate(self, ident):
        manifest = self._manifest(ident)
        root = self._folder(ident) / 'data'
        if linked(root) or not root.is_dir():
            raise ValueError('备份数据目录无效')
        if any(p.name in INTERNAL | SIDECARS for p in root.iterdir()):
            raise ValueError('备份包含运行锁或数据库日志文件')
        actual = {p.relative_to(root).as_posix(): p for p in safe_files(root)}
        # A snapshot must never contain live SQLite journals or internal lock files.
        all_names = {p.relative_to(root).as_posix() for p in safe_files(root, sidecars=True)}
        if set(actual) != set(manifest['files']) or all_names != set(actual):
            raise ValueError('备份文件清单不一致')
        for name, expected in manifest['files'].items():
            if (not isinstance(expected, dict) or actual[name].stat().st_size != expected.get('size')
                    or sha256(actual[name]) != expected.get('sha256')):
                raise ValueError(f'备份文件校验失败。{name}')
        for name in DATABASES:
            database_check(root / name, name)
        return manifest

    def list(self):
        result = []
        for folder in self.root.iterdir():
            if BACKUP_ID.fullmatch(folder.name):
                try:
                    item = self._manifest(folder.name)
                    result.append({k: item[k] for k in ('id', 'created', 'reason', 'size', 'source')})
                except (OSError, ValueError, KeyError):
                    result.append(dict(id=folder.name, invalid=True))
        return sorted(result, key=lambda item: item['id'], reverse=True)

    def _snapshot(self, reason):
        moment = self.now()
        ident = moment.strftime('%Y%m%dT%H%M%S%f') + '-' + uuid.uuid4().hex[:12]
        partial = self.root / ('.partial-' + ident)
        data = partial / 'data'
        data.mkdir(parents=True)
        try:
            for name in DATABASES:
                database_check(self.home / name, name)
                with closing(sqlite3.connect((self.home / name).as_uri() + '?mode=ro', uri=True)) as source:
                    with closing(sqlite3.connect(data / name)) as destination:
                        deadline = time.monotonic() + 120
                        def progress(status, remaining, total):
                            if time.monotonic() > deadline:
                                raise TimeoutError('数据库备份超时，原数据保持不变')
                        source.backup(destination, pages=256, progress=progress, sleep=.05)
                        destination.execute('PRAGMA journal_mode=DELETE')
            for source in safe_files(self.home):
                relative = source.relative_to(self.home)
                if len(relative.parts) == 1 and source.name in DATABASES:
                    continue
                target = data / relative
                target.parent.mkdir(parents=True, exist_ok=True)
                shutil.copy2(source, target)
            # Preserve empty managed directories as well.
            for directory, folders, files in os.walk(self.home):
                for name in folders:
                    (data / (Path(directory) / name).relative_to(self.home)).mkdir(parents=True, exist_ok=True)
            files = {p.relative_to(data).as_posix(): dict(size=p.stat().st_size, sha256=sha256(p))
                     for p in safe_files(data)}
            manifest = dict(format=1, id=ident, created=moment.isoformat(timespec='seconds'),
                            reason=reason, source=str(self.home), identity=self.identity,
                            size=sum(item['size'] for item in files.values()), files=files)
            for name in DATABASES:
                database_check(data / name, name)
            atomic_json(partial / 'manifest.json', manifest)
            # Flush file contents before publishing a complete snapshot.
            for path in safe_files(data):
                with path.open('r+b') as stream:
                    os.fsync(stream.fileno())
            os.replace(partial, self.root / ident)
            self.last_error = ''
            return manifest
        except Exception:
            # Never publish a partial backup. The source has not been changed.
            shutil.rmtree(partial, ignore_errors=True)
            raise

    def create(self):
        with self.gate.exclusive(self.idle):
            return self._public(self._snapshot('manual'))

    @staticmethod
    def _public(item):
        return {k: item[k] for k in ('id', 'created', 'reason', 'size', 'source')}

    def automatic(self):
        try:
            with self.gate.exclusive(self.idle):
                try:
                    state = metadata(self.state_path) if self.state_path.exists() else {}
                except ValueError:
                    # A damaged schedule must not permanently disable backups.
                    state = {}
                today = self.now().date().isoformat()
                if state.get('date') == today:
                    return False
                fingerprint = self.fingerprint()
                if state.get('fingerprint') == fingerprint:
                    return False
                item = self._snapshot('automatic')
                atomic_json(self.state_path, dict(date=today, fingerprint=self.fingerprint(), id=item['id']))
                self.prune()
                return True
        except MaintenanceBusy:
            return False
        except Exception as exc:
            self.last_error = '自动备份失败，原数据未改动。' + str(exc)[:300]
            print(self.last_error, file=sys.stderr, flush=True)
            return False

    def prune(self):
        """Keep seven daily snapshots plus one from each of four ISO weeks."""
        automatic = [i for i in self.list() if not i.get('invalid') and i['reason'] == 'automatic']
        keep, days, weeks = set(), set(), set()
        for item in automatic:
            moment = datetime.fromisoformat(item['created'])
            day, week = moment.date(), moment.isocalendar()[:2]
            if day not in days and len(days) < 7:
                keep.add(item['id'])
                days.add(day)
            if week not in weeks and len(weeks) < 4:
                keep.add(item['id'])
                weeks.add(week)
        for item in automatic:
            if item['id'] not in keep:
                shutil.rmtree(self._folder(item['id']))

    def recover_pending(self):
        """Resolve the existing journal before allowing a new restoration."""
        if self.journal.exists():
            journal = metadata(self.journal)
            if journal.get('format') != 1 or journal.get('home') != str(self.home):
                raise ValueError('恢复日志的数据目录不匹配，已停止启动')
            recovery_id = journal.get('complete_id') or journal.get('safety_id')
            self.validate(recovery_id)
            self._install(recovery_id)
            self.journal.unlink()
            self.recovered = True

    def before_open(self):
        """Recover an interrupted restore before any DB connection is opened."""
        self.recover_pending()
        if all((self.home / n).is_file() for n in DATABASES):
            for name in DATABASES:
                database_check(self.home / name, name)
            digest = hashlib.sha256()
            for name in ('storage.py', 'knowledge.py', 'catalog.py', 'desk.py'):
                digest.update((Path(__file__).parent / name).read_bytes())
            signature = digest.hexdigest()
            path = self.root / 'application.json'
            previous = metadata(path) if path.exists() else {}
            if previous.get('signature') != signature:
                self._snapshot('before-update')
                atomic_json(path, dict(signature=signature))

    def preview(self, ident):
        with self.gate.exclusive(self.idle):
            item = self.validate(ident)
            return dict(self._public(item), revision=self.fingerprint(), files=len(item['files']))

    def _install(self, ident):
        """Keep a durable safety snapshot while replacing managed top-level entries."""
        self.validate(ident)
        work = self.root / ('.restore-' + uuid.uuid4().hex)
        incoming, displaced = work / 'incoming', work / 'displaced'
        shutil.copytree(self._folder(ident) / 'data', incoming)
        displaced.mkdir()
        # Never move the open instance lock or the directory's identity marker.
        for path in list(self.home.iterdir()):
            if path.name not in INTERNAL:
                if linked(path):
                    raise ValueError('恢复目标中存在链接，已停止恢复')
                os.replace(path, displaced / path.name)
        for path in incoming.iterdir():
            os.replace(path, self.home / path.name)
        for name in DATABASES:
            database_check(self.home / name, name)
        # Displaced files remain available for diagnosis. No automatic removal.

    def restore(self, ident, revision, confirmed):
        if confirmed is not True:
            raise ValueError('请先明确确认恢复，恢复会替换当前数据')
        with self.gate.exclusive(self.idle):
            self.validate(ident)
            if not isinstance(revision, str) or revision != self.fingerprint():
                raise ValueError('当前数据已经改变，请重新预览并确认恢复')
            safety = self._snapshot('before-restore')
            atomic_json(self.journal, dict(format=1, home=str(self.home), safety_id=safety['id'], target_id=ident))
            try:
                if self.desk:
                    self.desk._close_for_restore()
                self._install(ident)
                if self.desk:
                    self.desk._open_after_restore()
                self.journal.unlink()
                self.state_path.unlink(missing_ok=True)
                return dict(restored=ident, safety_id=safety['id'], channels_stopped=True)
            except Exception as exc:
                try:
                    if self.desk:
                        self.desk._close_for_restore()
                    self._install(safety['id'])
                    if self.desk:
                        self.desk._open_after_restore()
                    self.journal.unlink()
                except Exception:
                    self.last_error = '恢复和回退未完成，服务已禁止数据操作。已保留恢复日志与原数据备份，请停止服务后重新启动以重试回退'
                    self.gate.block(self.last_error)
                    raise RuntimeError(self.last_error) from None
                raise ValueError('恢复失败，已回退至恢复前的数据。' + str(exc)[:300]) from None

    def restore_offline(self, ident):
        """The CLI confirms first and owns the instance lock, even with corrupt DBs."""
        self.validate(ident)
        self.recover_pending()
        valid = True
        try:
            for name in DATABASES:
                database_check(self.home / name, name)
        except ValueError:
            valid = False
        if valid:
            return self.restore(ident, self.fingerprint(), True)
        salvage = self.root / ('.salvage-' + uuid.uuid4().hex)
        salvage.mkdir()
        for path in list(self.home.iterdir()):
            if path.name not in INTERNAL:
                if linked(path):
                    raise ValueError('原数据包含链接，请先检查后恢复')
                if path.is_dir():
                    safe_files(path, sidecars=True)
                    shutil.copytree(path, salvage / path.name)
                else:
                    shutil.copy2(path, salvage / path.name)
        atomic_json(self.journal, dict(format=1, home=str(self.home), complete_id=ident,
                                       salvage=str(salvage)))
        self._install(ident)
        self.journal.unlink()
        self.state_path.unlink(missing_ok=True)
        return dict(restored=ident, salvage=str(salvage), channels_stopped=True)

    def status(self):
        return dict(data_dir=str(self.home), backup_dir=str(self.root), backups=self.list(),
                    error=self.last_error, recovered=self.recovered, automatic=True,
                    pending_restore=self.journal.exists(),
                    retention='保留最近 7 个有备份的日期及最近 4 个有备份的自然周，手动、更新前和恢复前备份保留')

    def call(self, data):
        action = data.get('op', 'status')
        if action == 'status':
            return self.status()
        if action == 'backup':
            return self.create()
        if action == 'preview':
            return self.preview(data.get('id'))
        if action == 'restore':
            return self.restore(data.get('id'), data.get('revision'), data.get('confirmed'))
        raise ValueError('未知数据管理操作')

    def start(self):
        if self.thread:
            return
        def run():
            while not self.stop.wait(60):
                self.automatic()
        self.automatic()
        self.thread = threading.Thread(target=run, name='lattice-backups', daemon=True)
        self.thread.start()

    def close(self):
        self.stop.set()
        if self.thread:
            self.thread.join()
