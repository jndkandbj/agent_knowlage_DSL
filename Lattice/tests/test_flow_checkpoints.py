"""Workflow checkpoints reuse known outputs and require review of uncertain calls."""
import copy
import os
from pathlib import Path
import tempfile
import threading
import time
import unittest
from unittest.mock import patch

from desk import Desk, Job
from flow_checkpoints import Checkpoints, eligibility


class CheckpointTest(unittest.TestCase):
    def test_eligibility_keeps_arbitrary_python_out_of_resume(self):
        allowed = 'a = ask("A", question)\nprint("first", a)\nresult = ask(agent="B", prompt=f"review {a}")'
        self.assertTrue(eligibility(allowed)['eligible'])
        for script in ['import os\nresult="ok"', 'result = question.upper()',
                       'result = [ask("A", question) for x in range(2)]',
                       'if question:\n result = ask("A", question)',
                       'ask = "renamed"\nresult="ok"', 'result=ask(question, question)',
                       'result=ask("A", question, prompt=question)']:
            with self.subTest(script=script):
                self.assertFalse(eligibility(script)['eligible'])

    def test_uncertain_checkpoint_requires_explicit_retry(self):
        old = [dict(agent='A',input='q',status='done',output='a'),
               dict(agent='B',input='a',status='pending')]
        record = {}
        checkpoint = Checkpoints(record, lambda: None, old)
        self.assertEqual(checkpoint.invoke('A','q',lambda: self.fail('repeated')), 'a')
        with self.assertRaisesRegex(ValueError, '确认重试'):
            checkpoint.invoke('B','a',lambda: 'b')
        checkpoint = Checkpoints({}, lambda: None, old, True)
        self.assertEqual(checkpoint.invoke('A','q',lambda: 'bad'), 'a')
        self.assertEqual(checkpoint.invoke('B','a',lambda: 'b'), 'b')
        self.assertEqual(old[1]['status'], 'pending')

    def test_sealed_checkpoint_rejects_late_result(self):
        record, saved, started, finish = {}, [], threading.Event(), threading.Event()
        checkpoint = Checkpoints(record, lambda: saved.append(copy.deepcopy(record)))
        errors = []
        def call():
            started.set()
            finish.wait(2)
            return 'late output'
        def run():
            try:
                checkpoint.invoke('A','q',call)
            except RuntimeError as error:
                errors.append(str(error))
        thread = threading.Thread(target=run)
        thread.start()
        self.assertTrue(started.wait(2))
        checkpoint.seal()
        finish.set()
        thread.join(2)
        self.assertFalse(thread.is_alive())
        self.assertTrue(errors)
        self.assertEqual(len(saved), 1)
        self.assertEqual(record['checkpoints'][0]['status'], 'pending')


class FlowRecoveryIntegration(unittest.TestCase):
    def setUp(self):
        env = patch.dict(os.environ, LATTICE_EMBED_BASE_URL='', LATTICE_EMBED_MODEL='', LATTICE_EMBED_API_KEY='')
        env.start()
        self.addCleanup(env.stop)
        tmp = tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        self.desk = Desk(Path(tmp.name)/'data')
        self.addCleanup(self.desk.close)
        self.script = 'first = ask("资料助手", question)\nresult = ask("验收专员", first)'
        self.flow = self.desk.call('save_flow', dict(name='续跑测试', script=self.script, question='q'))
        self.payload = dict(id=self.flow['id'], script=self.script, question='q', confirmed=True)

    def fail_second_step(self):
        job = Job()
        with patch.object(self.desk,'complete',side_effect=[('first output', []),RuntimeError('第二步失败')]) as complete:
            with self.assertRaisesRegex(RuntimeError, '第二步失败'):
                self.desk.run_flow(self.payload, job)
            self.assertEqual(complete.call_count, 2)
        record = self.desk.db.get('run',job.id)
        self.assertEqual([s['status'] for s in record['checkpoints']], ['done','uncertain'])
        self.assertEqual(record['status'],'error')
        return record

    def test_resume_reuses_first_step_and_requires_review_of_second(self):
        previous = self.fail_second_step()
        with patch.object(self.desk,'complete',return_value=('second output', [])) as complete:
            with self.assertRaisesRegex(ValueError,'确认重试'):
                self.desk.run_flow(dict(self.payload,resume_id=previous['id']),Job())
            self.assertEqual(complete.call_count,0)
            result = self.desk.run_flow(dict(self.payload,resume_id=previous['id'],retry_uncertain=True),Job())
            self.assertEqual(complete.call_count,1)
            self.assertEqual(complete.call_args.args[2],'first output')
        record = self.desk.db.get('run',result['id'])
        self.assertEqual(record['result'],'second output')
        self.assertEqual(record['parent_run'],previous['id'])
        self.assertTrue(record['checkpoints'][0]['reused'])
        self.assertEqual(record['status'],'done')

    def test_binding_or_input_change_rejects_resume(self):
        previous = self.fail_second_step()
        with self.assertRaisesRegex(ValueError, '输入已经改变'):
            self.desk.run_flow(dict(self.payload,question='changed',resume_id=previous['id'],retry_uncertain=True),Job())
        agent = next(a for a in self.desk.db.all('agent') if a['name']=='资料助手')
        self.desk.db.put('agent', dict(agent,revision='changed'))
        with self.assertRaisesRegex(ValueError,'配置已经改变'):
            self.desk.run_flow(dict(self.payload,resume_id=previous['id'],retry_uncertain=True),Job())

    def test_arbitrary_python_runs_normally_without_resume(self):
        script = 'import json\nresult = json.dumps({"q": question})'
        flow = self.desk.call('save_flow', dict(self.flow,script=script))
        result = self.desk.run_flow(dict(self.payload,script=script),Job())
        record = self.desk.db.get('run',result['id'])
        self.assertEqual(record['status'],'done')
        self.assertFalse(record['recovery']['eligible'])
        self.assertEqual(record['checkpoints'],[])


if __name__ == '__main__':
    unittest.main()
