"""Personal-use features, all isolated from real user data and paid providers."""
import json
import os
from pathlib import Path
import tempfile
import threading
import unittest
from unittest.mock import patch

import desk as desk_module
from desk import Desk, Job, MODES, mcp_config
from observability import RecordedJob
from provider_usage import ReportedUsage
from storage import Store

if __package__:
    from .test_engine import fake_model, final, action
else:
    from test_engine import fake_model, final, action


class PersonalFeaturesTest(unittest.TestCase):
    def setUp(self):
        env = patch.dict(os.environ, LATTICE_EMBED_BASE_URL='', LATTICE_EMBED_MODEL='', LATTICE_EMBED_API_KEY='')
        env.start()
        self.addCleanup(env.stop)
        tmp = tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        self.desk = Desk(Path(tmp.name) / 'data')
        self.addCleanup(lambda: self.desk.close())
        self.kb = self.desk.state()['bases'][0]['id']

    def agent(self, config, **kwargs):
        model = self.desk.call('save_model', dict(config, name='测试模型', api_key=''))
        data = dict(name='测试 Agent', model_id=model['id'], kb_ids=[], tools=[], mcp=[], modes=MODES)
        data.update(kwargs)
        return self.desk.call('save_agent', data)

    def test_preferences_apply_to_browser_only_and_context_edits_check_version(self):
        self.desk.call('preferences', {'text':'始终使用中文回答 PREF_MARKER'})
        with fake_model(final('首答'), final('渠道'), final('工作流')) as (cfg, requests):
            agent = self.agent(cfg)
            result = self.desk.chat(dict(agent_id=agent['id'], question='网页'), Job())
            thread = result['thread_id']
            self.desk.external_ask(agent['id'], '渠道', 'channel:user')
            model = self.desk.catalog.get(agent['model_id'], 'chat')
            self.desk.complete(agent, model, '工作流', Job())
            self.assertIn('PREF_MARKER', requests[0][2]['messages'][0]['content'])
            for request in requests[1:]:
                self.assertNotIn('PREF_MARKER', json.dumps(request[2]))
        original = self.desk.db.context_messages(thread)
        saved = self.desk.call('save_context', dict(id=thread, version=0, summary='用户编辑'))
        with self.assertRaisesRegex(ValueError, '已经更新'):
            self.desk.call('save_context', dict(id=thread, version=0, summary='过期'))
        self.desk.active_threads.add(thread)
        with self.assertRaisesRegex(ValueError, '等待'):
            self.desk.call('save_context', dict(id=thread, version=saved['version'], summary='运行中'))
        self.desk.active_threads.clear()
        cleared = self.desk.call('save_context', dict(id=thread, version=saved['version'], summary=''))
        self.assertEqual(cleared['covered_seq'], 0)
        self.assertEqual(original, self.desk.db.context_messages(thread))

    def test_same_thread_rejects_concurrent_chat_and_records_failures(self):
        with fake_model(final()) as (cfg, _):
            agent = self.agent(cfg)
            first = self.desk.chat(dict(agent_id=agent['id'], question='首轮'), Job())
        thread = first['thread_id']
        self.desk.active_threads.add(thread)
        with self.assertRaisesRegex(ValueError, '上一条消息'):
            self.desk.chat(dict(agent_id=agent['id'], thread_id=thread, question='重复'), Job())
        self.desk.active_threads.clear()
        job = Job()
        with patch.object(self.desk, 'complete', side_effect=RuntimeError('测试失败')):
            with self.assertRaisesRegex(RuntimeError, '测试失败'):
                self.desk.chat(dict(agent_id=agent['id'], thread_id=thread, question='失败'), job)
        run = self.desk.db.get('chat_run', job.id)
        self.assertEqual(run['status'], 'error')
        self.assertEqual(run['error'], '测试失败')
        self.assertGreaterEqual(run['elapsed_ms'], 0)
        self.assertNotIn(thread, self.desk.active_threads)
        self.assertEqual(len(self.desk.db.context_messages(thread)), 2)

    def test_automatic_summary_runs_through_sdk_without_exposing_summary_deltas(self):
        with fake_model(*[final('保留的要求') for _ in range(20)]) as (cfg, requests):
            agent = self.agent(dict(cfg, context_tokens=4096, output_tokens=512))
            result = self.desk.chat(dict(agent_id=agent['id'], question='首问'), Job())
            thread = self.desk.db.get('thread', result['thread_id'])
            for i in range(9):
                self.desk.db.append(thread, dict(role='user', text='u'*500), dict(role='assistant', text='a'*500))
            original = self.desk.db.context_messages(thread['id'])
            job = Job()
            self.desk.chat(dict(agent_id=agent['id'], thread_id=thread['id'], question='继续'), job)
        summary_requests = [r for r in requests if r[2]['messages'][0]['content'].startswith('将对话压缩')]
        self.assertTrue(summary_requests)
        self.assertEqual([v for k,v in job.events if k=='delta'], ['保留的要求'])
        usages = [v for k,v in job.events if k=='usage']
        self.assertEqual(sum(v['purpose']=='summary' for v in usages), len(summary_requests))
        self.assertTrue(all(v['input_tokens'] is None for v in usages))
        self.assertEqual(original, self.desk.db.context_messages(thread['id'])[:-2])
        self.assertIn('压缩摘要', json.dumps(requests[-1][2], ensure_ascii=False))

    def test_cancelled_chat_is_durable_and_does_not_append_a_complete_answer(self):
        with fake_model(final()) as (cfg, _):
            agent = self.agent(cfg)
        job = Job()
        def cancel(*args, **kwargs):
            job.emit('delta', '部分输出')
            job.stop.set()
            raise RuntimeError('已取消')
        with patch.object(self.desk, 'complete', side_effect=cancel):
            with self.assertRaisesRegex(RuntimeError, '取消'):
                self.desk.chat(dict(agent_id=agent['id'], question='停止'), job)
        record = self.desk.db.get('chat_run', job.id)
        self.assertEqual(record['status'], 'cancelled')
        messages = self.desk.db.messages(record['thread_id'])
        self.assertEqual([m['status'] for m in messages], ['cancelled', 'cancelled'])
        self.assertEqual(messages[0]['text'], '停止')
        self.assertEqual(self.desk.db.context_messages(record['thread_id']), [])

    def test_search_knowledge_is_called_through_sdk_and_scoped(self):
        hit = dict(kb_id=self.kb, doc_id='doc', mode='rag', title='资料', text='证据')
        with fake_model(action(('search_knowledge', {'query':'进一步检索'})), final('依据 [1]')) as (cfg, requests):
            agent = self.agent(cfg, kb_ids=[self.kb])
            with patch.object(self.desk.catalog, 'search', return_value=[hit]) as search:
                result = self.desk.chat(dict(agent_id=agent['id'], question='初始提问'), Job())
            self.assertEqual(search.call_args_list[0].args, ([self.kb], '初始提问', MODES, 7))
            self.assertEqual(search.call_args_list[1].args, ([self.kb], '进一步检索', MODES, 5))
            tools = [m for m in requests[-1][2]['messages'] if m['role'] == 'tool']
            self.assertEqual(json.loads(tools[0]['content'])['sources'][0]['number'], 1)
            self.assertEqual(result['answer'], '依据 [1]')

    def test_search_source_numbers_remain_stable_and_cap_at_forty(self):
        def hit(i):
            return dict(kb_id=self.kb, doc_id=str(i), mode='rag', title=str(i), text='证据'+str(i))
        with fake_model(final()) as (cfg, _):
            agent = self.agent(cfg, kb_ids=[self.kb])
        responses = [[hit(0)]] + [[dict(hit(0), score=0.8)]] + [[hit(i) for i in range(n,n+5)] for n in range(1,51,5)]
        captured = []
        def run(config, messages, **kwargs):
            search = kwargs['delegations']['search_knowledge']
            for i in range(11):
                captured.append(json.loads(search('查询'+str(i))))
            return '完成'
        with patch.object(self.desk.catalog, 'search', side_effect=responses), patch.object(desk_module.engine, 'run', side_effect=run):
            job = Job()
            self.desk.chat(dict(agent_id=agent['id'], question='提问'), job)
        self.assertEqual(captured[0]['sources'][0]['number'], 1)
        sources = [v for k,v in job.events if k == 'sources'][-1]
        self.assertEqual(len(sources), 40)
        self.assertEqual([s['doc_id'] for s in sources], [str(i) for i in range(40)])
        self.assertEqual(captured[-1]['sources'], [])

    def test_mcp_credentials_are_encrypted_hidden_and_cleared_on_endpoint_change(self):
        server = self.desk.call('save_mcp', dict(name='remote', transport='streamable_http',
            url='https://example.com/mcp', bearer_token='private-token'))
        self.assertTrue(server['has_token'])
        self.assertNotIn('private-token', json.dumps(self.desk.state()))
        raw = self.desk.db.get('mcp', server['id'])
        self.assertNotEqual(raw['token'], 'private-token')
        self.assertEqual(mcp_config(raw, credentials=True)['_token'], 'private-token')
        server = self.desk.call('save_mcp', dict(server, url='https://example.org/mcp'))
        self.assertFalse(server['has_token'])
        with self.assertRaisesRegex(ValueError, '确认'):
            self.desk.test_mcp({'id':server['id']}, Job())


class UsageAndRecordsTest(unittest.TestCase):
    def test_openai_cumulative_usage_is_not_added_twice(self):
        usage = ReportedUsage('openai')
        event = dict(usage=dict(prompt_tokens=12, completion_tokens=5, total_tokens=17))
        usage.observe(event)
        usage.observe(event)
        self.assertEqual((usage.data()['input_tokens'], usage.data()['output_tokens'], usage.data()['total_tokens']), (12,5,17))

    def test_anthropic_cache_tokens_and_output_deltas(self):
        usage = ReportedUsage('anthropic')
        event = dict(message=dict(usage=dict(input_tokens=10, output_tokens=1,
                     cache_read_input_tokens=20, cache_creation_input_tokens=30)))
        usage.observe(event)
        usage.observe(event)
        usage.observe(dict(usage=dict(output_tokens=7)))
        self.assertEqual((usage.data()['input_tokens'], usage.data()['output_tokens'], usage.data()['total_tokens']), (60,7,67))

    def test_gemini_reasoning_and_unknown_usage(self):
        usage = ReportedUsage('gemini')
        self.assertIsNone(usage.data()['total_tokens'])
        self.assertFalse(usage.data()['reported'])
        usage.observe(dict(usageMetadata=dict(promptTokenCount=10,candidatesTokenCount=8,
                     thoughtsTokenCount=4,totalTokenCount=22)))
        usage.observe(dict(usageMetadata=dict(promptTokenCount=10,candidatesTokenCount=8,
                     thoughtsTokenCount=4,totalTokenCount=22)))
        self.assertEqual((usage.data()['input_tokens'], usage.data()['output_tokens'], usage.data()['total_tokens']), (10,12,22))

    def test_records_survive_restart_and_thread_removal_cascades(self):
        with tempfile.TemporaryDirectory() as tmp:
            path = Path(tmp)/'records.db'
            store = Store(path)
            job = Job()
            recorded = RecordedJob(job, store, 'thread', 'agent', 'model')
            recorded.emit('delta', 'partial')
            recorded.emit('usage', ReportedUsage('openai').data())
            store.put('context', dict(id='thread',summary='summary'))
            store = Store(path)
            store.recover_runs()
            record = store.get('chat_run', job.id)
            self.assertEqual(record['status'], 'interrupted')
            self.assertEqual(record['partial'], 'partial')
            self.assertIsNone(record['events'][0][1]['input_tokens'])
            store.remove('thread', 'thread')
            self.assertEqual(store.chat_runs('thread'), [])
            self.assertEqual(store.get('context', 'thread', True), {})

    def test_recorded_job_event_limit_and_final_status(self):
        with tempfile.TemporaryDirectory() as tmp:
            store = Store(Path(tmp)/'records.db')
            recorded = RecordedJob(Job(), store, 'thread', 'agent', 'model')
            recorded.emit('delta', 'x'*210000)
            recorded.stop.set()
            recorded.finish('已停止')
            result = store.get('chat_run', recorded.id)
            self.assertEqual(result['status'], 'cancelled')
            self.assertEqual(len(result['partial']), 200000)
            self.assertGreaterEqual(result['elapsed_ms'], 0)


if __name__ == '__main__':
    unittest.main()
