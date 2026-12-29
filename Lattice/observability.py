"""Local, bounded run records. No credentials or hidden model reasoning."""
import time
import threading


class RecordedJob:
    def __init__(self, job, store, thread_id, agent_id, model_id):
        self.job, self.store = job, store
        self.record = dict(id=job.id, thread_id=thread_id, agent_id=agent_id, model_id=model_id,
                           status='running', started=int(time.time()*1000), events=[], partial='', approval_history_available=True)
        self.last_save = 0
        job.on_approval = self._approval
        self.record_lock = threading.RLock()
        self.flush()

    def _approval(self, name, details, approved):
        with self.record_lock:
            if len(self.record['events']) < 2000:
                self.record['events'].append(['approval', dict(
                    tool=name, details=str(details)[:2000], approved=bool(approved),
                    at=int(time.time()*1000))])
            self.flush()

    def __getattr__(self, key):
        return getattr(self.job, key)

    def flush(self):
        with self.record_lock:
            self.store.put('chat_run', self.record)
            self.last_save = time.monotonic()

    def emit(self, kind, data):
        self.job.emit(kind, data)
        with self.record_lock:
            if kind == 'delta':
                self.record['partial'] = (self.record['partial'] + data)[:200000]
            elif kind == 'sources':
                self.record['sources'] = data
            elif kind in ('tool', 'usage', 'context', 'mcp', 'warning', 'budget', 'file_change', 'delegation_start', 'delegation_end'):
                if len(self.record['events']) < 2000:
                    self.record['events'].append([kind, data])
            if kind != 'delta' or time.monotonic() - self.last_save > 1:
                self.flush()

    def finish(self, error=''):
        with self.record_lock:
            self.record.update(status='cancelled' if self.stop.is_set() else 'error' if error else 'done',
                               error=error[:2000], ended=int(time.time()*1000))
            self.record['budget'] = self.budget.snapshot() if getattr(self, 'budget', None) else {}
            self.record['elapsed_ms'] = self.record['ended'] - self.record['started']
            self.flush()

    def details(self):
        return {k: self.record[k] for k in ('id', 'events', 'elapsed_ms', 'status')}
