"""Task recovery, file safety, shared budgets and isolated evaluation checks."""
import base64
import json
import os
from pathlib import Path
import tempfile
import threading
import unittest
from unittest.mock import patch

import desk as desk_module
import engine
import evaluation
from desk import Desk, Job, MODES
from file_changes import FileChanges, digest
from observability import RecordedJob
from storage import Store
from task_budget import TaskBudget, limits
from test_engine import MESSAGE, action, fake_model, final, response


class IsolatedDeskTest(unittest.TestCase):
    def setUp(self):
        self.temp = tempfile.TemporaryDirectory()
        self.addCleanup(self.temp.cleanup)
        self.root = Path(self.temp.name).resolve()
        self.desk = Desk(self.root / 'data')
        self.addCleanup(self.desk.close)

    def agent(self, config, name='测试助手', **kwargs):
        model = self.desk.call('save_model', dict(config, name=name+'模型', api_key=''))
        return self.desk.call('save_agent', dict(name=name, model_id=model['id'],
            kb_ids=[], tools=[], mcp=[], modes=MODES, **kwargs))

    def test_failed_attachment_survives_and_retry_uses_original_material(self):
        with fake_model(final('已按原附件回答')) as (cfg, requests):
            agent = self.agent(cfg)
            job = Job()
            attachment = dict(name='notes.txt', data=base64.b64encode(b'ORIGINAL_ATTACHMENT').decode())
            with patch.object(self.desk, 'complete', side_effect=RuntimeError('fixture failure')):
                with self.assertRaisesRegex(RuntimeError, 'fixture failure'):
                    self.desk.chat(dict(agent_id=agent['id'], question='ORIGINAL_QUESTION', attachments=[attachment]), job)
            thread = self.desk.db.get('chat_run', job.id)['thread_id']
            original = self.desk.db.messages(thread)
            self.assertEqual([m['status'] for m in original], ['error', 'error'])
            self.assertEqual(original[0]['attachments'][0]['text'], 'ORIGINAL_ATTACHMENT')
            self.assertEqual(self.desk.db.context_messages(thread), [])
            result = self.desk.chat(dict(agent_id=agent['id'], thread_id=thread,
                retry_run_id=job.id, question='REPLACEMENT_QUESTION', attachments=[]), Job())
            self.assertEqual(result['answer'], '已按原附件回答')
            payload = json.dumps(requests[0][2], ensure_ascii=False)
            self.assertIn('ORIGINAL_ATTACHMENT', payload)
            self.assertIn('ORIGINAL_QUESTION', payload)
            self.assertNotIn('REPLACEMENT_QUESTION', payload)
            self.assertEqual(len(self.desk.db.messages(thread)), 4)
            self.assertEqual(len(self.desk.db.context_messages(thread)), 2)

    def test_restart_recovers_partial_reply_and_is_idempotent(self):
        thread = self.desk.db.put('thread', dict(id='pending-thread'))
        job = Job()
        self.desk.db.append(thread, dict(role='user', text='saved', run_id=job.id,
                                       status='running', attachments=[dict(name='keep.txt', text='keep')]))
        record = RecordedJob(job, self.desk.db, thread['id'], 'agent', 'model')
        record.emit('delta', 'partial reply')
        record.emit('tool', dict(name='edit_file', status='done'))
        self.desk.db.recover_runs()
        self.desk.db.recover_runs()
        messages = self.desk.db.messages(thread['id'])
        self.assertEqual(len(messages), 2)
        self.assertEqual([m['status'] for m in messages], ['interrupted', 'interrupted'])
        self.assertEqual(messages[1]['text'], 'partial reply')
        self.assertEqual(messages[1]['tools'][0]['name'], 'edit_file')
        self.assertEqual(messages[0]['attachments'][0]['text'], 'keep')
        self.assertEqual(self.desk.db.get('chat_run', job.id)['status'], 'interrupted')

    def test_restart_recovers_input_saved_before_run_record(self):
        thread = self.desk.db.put('thread', dict(id='orphan-input'))
        self.desk.db.append(thread, dict(role='user', text='saved', run_id='orphan', status='running'))
        self.desk.db.recover_runs()
        self.assertEqual(self.desk.db.get('chat_run', 'orphan')['status'], 'interrupted')
        self.assertEqual(len(self.desk.db.messages(thread['id'])), 2)

    def test_request_id_deduplicates_and_tasks_expose_reconnection_metadata(self):
        entered, release, calls = threading.Event(), threading.Event(), []
        self.addCleanup(release.set)
        def work(job):
            calls.append(job.id)
            job.thread_id = 'live-thread'
            job.emit('delta', 'stream before reload')
            entered.set()
            release.wait(5)
            return dict(thread_id='live-thread')
        first = self.desk.start(work, kind='chat', request_id='same-request')
        self.assertTrue(entered.wait(2))
        second = self.desk.start(work, kind='chat', request_id='same-request')
        self.assertEqual(first, second)
        task = next(t for t in self.desk.call('tasks', {}) if t['id'] == first['id'])
        self.assertEqual((task['thread_id'], task['request_id'], task['kind']),
                         ('live-thread', 'same-request', 'chat'))
        self.assertEqual(self.desk.call('poll', dict(id=first['id']))['events'],
                         [('delta', 'stream before reload')])
        self.assertEqual(len(calls), 1)
        release.set()

    def test_summaries_children_and_workflow_use_same_budget(self):
        with fake_model(final()) as (cfg, _):
            child = self.agent(cfg, name='子助手')
            parent = self.agent(dict(cfg, context_tokens=4096, output_tokens=512),
                                child_agent_ids=[child['id']])
        job = Job()
        job.budget = TaskBudget()
        seen = []
        def run(config, messages, **kwargs):
            seen.append(kwargs['budget'])
            kwargs['budget'].begin(1, 1)
            kwargs['budget'].finish(2, {'total_tokens':2})
            if 'ask_agent' in kwargs.get('delegations', {}) and len(seen) == 1:
                kwargs['delegations']['ask_agent'](child['id'], 'child')
            return '摘要或回答'
        with patch.object(desk_module.engine, 'run', side_effect=run):
            self.desk.complete(parent, self.desk.catalog.get(parent['model_id'], 'chat'), 'parent', job, local=True)
            flow = self.desk.call('save_flow', dict(name='共享预算流程', question='q',
                script='result = ask("子助手", question)'))
            self.desk.run_flow(dict(id=flow['id'], question='q', script=flow['script'], confirmed=True), job)
            thread = self.desk.db.put('thread', dict(id='summary-test', revision='x'))
            for _ in range(9):
                self.desk.db.append(thread, dict(role='user', text='u'*500), dict(role='assistant', text='a'*500))
            self.desk.complete(parent, self.desk.catalog.get(parent['model_id'], 'chat'), '继续', job, thread=thread)
        self.assertGreaterEqual(len(seen), 5)
        self.assertTrue(all(value is job.budget for value in seen))
        self.assertEqual(job.budget.calls, len(seen))


class FileSafetyTest(unittest.TestCase):
    def setUp(self):
        temp = tempfile.TemporaryDirectory()
        self.addCleanup(temp.cleanup)
        self.root = Path(temp.name).resolve()
        self.changes = FileChanges(Store(self.root/'changes.db'))
        self.previews = []

    def write(self, name, text, **kwargs):
        return engine._write(self.root, name, text, self.previews.append, self.changes, 'test-run', **kwargs)

    def test_read_version_hash_covers_original_bytes_and_is_usable_for_edit(self):
        path = self.root / 'note.md'
        original = b'\xef\xbb\xbfhead\r\nversion one\r\ntail\r\n'
        path.write_bytes(original)
        result = engine._perform('read_file', dict(path='note.md', start_line=2), self.root,
                                 {}, lambda _: None, lambda: False, (), (), {})
        header, text = result.split('\n\n', 1)
        self.assertEqual(header, '文件 SHA256 ' + digest(original))
        self.assertEqual(text, 'version one\r\ntail\r\n')
        self.write('note.md', 'version two', old_text='version one', expected=header.split()[-1])
        self.assertEqual(path.read_bytes(), original.replace(b'one', b'two'))

    def test_unique_edit_preserves_bytes_and_diff_is_visible(self):
        path = self.root/'note.md'
        original = b'head\r\nversion one\r\ntail\r\n'
        path.write_bytes(original)
        self.write('note.md', 'version two', old_text='version one', expected=digest(original))
        self.assertEqual(path.read_bytes(), original.replace(b'one', b'two'))
        self.assertIn('-version one', self.previews[0])
        self.assertIn('+version two', self.previews[0])
        record = self.changes.list(self.root)[0]
        self.assertNotIn('before', record)
        self.assertEqual(record['run_id'], 'test-run')
        self.changes.undo(self.root, record['id'], self.previews.append, engine._path)
        self.assertEqual(path.read_bytes(), original)

    def test_ambiguous_edit_and_stale_sha_do_not_request_approval(self):
        path = self.root/'note.md'
        path.write_text('same same', encoding='utf-8')
        for kwargs, message in [(dict(old_text='same'), '唯一匹配'),
                                (dict(old_text='same same', expected='stale'), 'SHA256')]:
            with self.subTest(kwargs=kwargs), self.assertRaisesRegex(ValueError, message):
                self.write('note.md', 'next', **kwargs)
        self.assertEqual(path.read_text(), 'same same')
        self.assertEqual(self.previews, [])

    def test_file_changed_during_approval_is_not_overwritten(self):
        path = self.root/'note.md'
        path.write_text('before', encoding='utf-8')
        with self.assertRaisesRegex(ValueError, '等待审批期间'):
            engine._write(self.root, 'note.md', 'agent', lambda _: path.write_text('external'), self.changes)
        self.assertEqual(path.read_text(), 'external')
        self.assertEqual(self.changes.list(self.root), [])

    def test_new_file_undo_removes_file_and_refuses_later_changes(self):
        self.write('new.txt', 'created')
        record = self.changes.list(self.root)[0]
        self.changes.undo(self.root, record['id'], lambda _: None, engine._path)
        self.assertFalse((self.root/'new.txt').exists())
        self.write('later.txt', 'first')
        record = self.changes.list(self.root)[0]
        (self.root/'later.txt').write_text('external')
        with self.assertRaisesRegex(ValueError, '又发生变化'):
            self.changes.undo(self.root, record['id'], lambda _: self.fail('approval requested'), engine._path)
        self.assertEqual((self.root/'later.txt').read_text(), 'external')

    def test_undo_rechecks_after_approval(self):
        self.write('note.md', 'created')
        record = self.changes.list(self.root)[0]
        with self.assertRaisesRegex(ValueError, '等待审批期间'):
            self.changes.undo(self.root, record['id'], lambda _: (self.root/'note.md').write_text('changed'), engine._path)
        self.assertEqual((self.root/'note.md').read_text(), 'changed')


class BudgetAndEvaluationTest(unittest.TestCase):
    def test_invalid_budgets_are_rejected(self):
        for config in ({'unknown':1}, {'max_calls':True}, {'max_tokens':0}, {'timeout_seconds':86401}):
            with self.subTest(config=config), self.assertRaises(ValueError):
                limits(config)

    def test_call_token_time_and_tool_limits(self):
        budget = TaskBudget({'max_calls':1})
        value = budget.begin(10, 20)
        budget.finish(value, {'total_tokens':12})
        with self.assertRaisesRegex(RuntimeError, '模型请求次数'):
            budget.begin(1, 1)
        budget = TaskBudget({'max_tokens':30})
        value = budget.begin(10, 20)
        budget.finish(value, {'total_tokens':None})
        self.assertEqual(budget.snapshot()['unknown_requests'], 1)
        with self.assertRaisesRegex(RuntimeError, 'token 用量'):
            budget.tool()
        budget = TaskBudget({'max_tool_calls':1})
        budget.tool()
        with self.assertRaisesRegex(RuntimeError, '工具调用次数'):
            budget.tool()
        budget = TaskBudget({'timeout_seconds':1})
        budget.started -= 2
        with self.assertRaisesRegex(RuntimeError, '时间上限'):
            budget.check()

    def test_token_exhaustion_blocks_actual_tool_invocation(self):
        frames = [dict(choices=[dict(delta=dict(tool_calls=[dict(id='call', function=dict(name='read_file',
            arguments=json.dumps({'path':'note.md'})))]), finish_reason='tool_calls')]),
            dict(choices=[], usage=dict(prompt_tokens=250000, completion_tokens=1, total_tokens=250001))]
        budget = TaskBudget()
        with fake_model(response(frames)) as (cfg, requests), patch.object(engine, '_action') as tool:
            with self.assertRaisesRegex(RuntimeError, '预算'):
                engine.run(cfg, MESSAGE, tools=['read'], budget=budget)
            tool.assert_not_called()
            self.assertEqual(len(requests), 1)

    def test_dataset_requires_explicit_write_approval_and_checks_real_files(self):
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp).resolve()
            dataset = root/'cases.jsonl'
            dataset.write_text(json.dumps(dict(id='a', question='q', must_contain=['x'], allowed_tools=['write'])), encoding='utf-8')
            with self.assertRaisesRegex(ValueError, 'approve_writes'):
                evaluation._read_dataset(dataset)
            for name in ('../outside.txt', 'C:\\outside.txt', '/outside.txt'):
                with self.subTest(name=name), self.assertRaises(ValueError):
                    evaluation._project_path(root, name)
            (root/'note.md').write_text('actual', encoding='utf-8')
            checks, passed = evaluation._check_case(dict(files_equal={'note.md':'expected'}), '', [], {}, root)
            self.assertFalse(passed)
            self.assertEqual(checks[0]['check'], 'file_content')


if __name__ == '__main__':
    unittest.main()
