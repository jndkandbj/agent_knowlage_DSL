"""Write-ahead file changes stored in the application database, outside projects."""
import base64
import difflib
import hashlib
from contextlib import closing
import json
import threading
from storage import uid


def digest(data):
    return hashlib.sha256(data).hexdigest() if data is not None else 'missing'


def preview(path, before, after):
    old = (before or b'').decode('utf-8').splitlines(keepends=True)
    new = (after or b'').decode('utf-8').splitlines(keepends=True)
    diff = ''.join(difflib.unified_diff(old, new, fromfile=str(path), tofile=str(path)))
    if len(diff) > 24000:
        diff = diff[:24000] + '\n[差异预览已截断，请检查文件后再决定]\n'
    return f'{path}\n原 SHA256 {digest(before)}\n新 SHA256 {digest(after)}\n\n{diff}'


class FileChanges:
    def __init__(self, store):
        self.store = store
        self.lock = threading.RLock()

    def prepare(self, root, path, before, after, run_id=''):
        item = dict(id=uid(), root=str(root), path=str(path.relative_to(root)),
                    before=None if before is None else base64.b64encode(before).decode(),
                    after_hash=digest(after), before_hash=digest(before), status='pending', run_id=run_id)
        self.store.put('file_change', item)
        return item

    def finish(self, item):
        item['status'] = 'done'
        self.store.put('file_change', item)

    def list(self, root):
        with closing(self.store.connect()) as db:
            return [json.loads(row[0]) for row in db.execute(
                "SELECT json_remove(body,'$.before') FROM records WHERE kind='file_change' "
                "AND json_extract(body,'$.root')=? ORDER BY modified DESC LIMIT 100", (str(root),))]

    def undo(self, root, ident, confirm, path_check):
        # Approval happens without holding the app-wide file lock.
        with self.lock:
            item = self.store.get('file_change', ident)
            if item.get('root') != str(root) or item.get('status') != 'done':
                raise ValueError('此修改不属于当前项目、尚未确认完成或已经撤销')
            path = path_check(root, item['path'])
            before = None if item['before'] is None else base64.b64decode(item['before'], validate=True)
            current = path.read_bytes() if path.exists() else None
            if digest(current) != item['after_hash']:
                raise ValueError('文件在该次修改后又发生变化，请先检查差异，未执行撤销')
        confirm('撤销文件修改\n' + preview(path, current, before))
        with self.lock:
            latest = self.store.get('file_change', ident)
            if latest.get('status') != 'done':
                raise ValueError('此修改已经撤销或状态已变化')
            if path_check(root, item['path']) != path or (path.read_bytes() if path.exists() else None) != current:
                raise ValueError('等待审批期间文件已变化，未执行撤销')
            if before is None:
                path.unlink()
            else:
                from engine import _atomic_write
                _atomic_write(path, before)
            item['status'] = 'undone'
            self.store.put('file_change', item)
            return '已撤销 ' + item['path']
