"""Context compaction against isolated databases, without model requests."""
import copy
from pathlib import Path
import tempfile
import unittest

import conversation
from storage import Store


class ConversationTest(unittest.TestCase):
    def setUp(self):
        tmp = tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        self.store = Store(Path(tmp.name) / 'records.db')
        self.thread = dict(id='thread', revision='rev')
        self.config = dict(context_tokens=4096, output_tokens=512)
        self.events, self.calls = [], []

    def summary(self, previous, materials):
        self.calls.append((previous, copy.deepcopy(materials)))
        return '保留要求、决定及未完成事项'

    def prepare(self, summary=None, current=128):
        return conversation.prepare(self.store, self.thread, self.config, current,
                                    summary or self.summary,
                                    lambda k, v: self.events.append((k, v)))

    def append(self, *messages):
        self.store.append(self.thread, *messages)

    def test_recent_history_uses_all_messages_without_old_twelve_message_limit(self):
        for i in range(10):
            self.append(dict(role='user', text=str(i)), dict(role='assistant', text='ok'))
        result = self.prepare()
        self.assertEqual(len(result), 20)
        self.assertEqual(result[0]['text'], '0')
        self.assertEqual(self.calls, [])

    def test_compaction_preserves_original_messages_and_recent_complete_turns(self):
        for i in range(8):
            self.append(dict(role='user', text=str(i) + 'a'*499),
                        dict(role='assistant', text='b'*500))
        original = self.store.context_messages('thread')
        result = self.prepare()
        context = self.store.get('context', 'thread')
        self.assertTrue(self.calls)
        self.assertGreater(context['covered_seq'], 0)
        self.assertEqual(result[0]['role'], 'user')
        self.assertIn('压缩摘要', result[0]['text'])
        self.assertEqual(result[1]['role'], 'user')
        self.assertEqual(result[-1]['text'], 'b'*500)
        self.assertEqual(original, self.store.context_messages('thread'))
        before = len(self.calls)
        self.prepare()
        self.assertEqual(len(self.calls), before)

    def test_large_single_message_is_fully_chunked_before_coverage_advances(self):
        text = '长消息内容'*1800
        self.append(dict(role='user', text=text), dict(role='assistant', text='answer'))
        original = self.store.context_messages('thread')
        self.prepare()
        self.assertGreater(len(self.calls), 2)
        reconstructed = ''.join(m['text'].split('\n', 1)[1]
                                for _, batch in self.calls for m in batch
                                if m['text'].startswith('[同一历史消息的连续片段]'))
        self.assertEqual(reconstructed, text)
        self.assertEqual(self.store.get('context', 'thread')['covered_seq'], original[-1]['seq'])
        self.assertEqual(original, self.store.context_messages('thread'))

    def test_chunk_failure_does_not_advance_that_message_checkpoint(self):
        self.append(dict(role='user', text='内容'*6000))
        self.store.put('context', dict(id='thread', revision='rev', summary='原摘要',
                                       covered_seq=0, version=4))
        original = self.store.context_messages('thread')
        calls = []
        def fail(previous, materials):
            calls.append(materials)
            if len(calls) == 2:
                raise RuntimeError('模型中断')
            return '临时压缩'
        with self.assertRaisesRegex(RuntimeError, '中断'):
            self.prepare(fail)
        context = self.store.get('context', 'thread')
        self.assertEqual((context['summary'], context['covered_seq'], context['version']), ('原摘要', 0, 4))
        self.assertEqual(original, self.store.context_messages('thread'))

    def test_cancelled_summary_keeps_messages_and_checkpoint(self):
        self.append(dict(role='user', text='a'*10000))
        def cancel(*args):
            raise RuntimeError('已取消')
        with self.assertRaisesRegex(RuntimeError, '取消'):
            self.prepare(cancel)
        self.assertEqual(self.store.get('context', 'thread', True), {})
        self.assertEqual(len(self.store.context_messages('thread')), 1)

    def test_invalid_summaries_do_not_replace_context(self):
        self.append(dict(role='user', text='a'*10000))
        for value in ('', 'a'*1000, None):
            with self.subTest(value=type(value).__name__):
                with self.assertRaisesRegex(ValueError, '压缩'):
                    self.prepare(lambda *_: value)
                self.assertEqual(self.store.get('context', 'thread', True), {})

    def test_manual_summary_budget_and_revision_are_checked(self):
        for summary, rev, expected in [('a'*1000, 'rev', '手动摘要'), ('ok', 'other', '配置不一致')]:
            self.store.put('context', dict(id='thread', revision=rev, summary=summary, covered_seq=0))
            with self.assertRaisesRegex(ValueError, expected):
                self.prepare()

    def test_oversized_current_input_does_not_request_a_model(self):
        with self.assertRaisesRegex(ValueError, '本次提问'):
            self.prepare(current=10000)
        self.assertEqual(self.calls, [])

    def test_image_estimate_ignores_base64_size_and_preserves_warning(self):
        image = dict(role='user', text='看图', attachments=[dict(kind='image', name='x.png', data='A'*100000)])
        self.assertGreater(conversation.message_cost(image), 8192)
        self.assertIn('无法保存完整视觉细节', conversation.material(image)['text'])
        self.assertLess(conversation.request_cost('', [{'type':'image_url', 'image_url':{'url':'A'*100000}}], []), 9000)


if __name__ == '__main__':
    unittest.main()
