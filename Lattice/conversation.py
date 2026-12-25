"""Provider-independent context summaries. Original messages remain unchanged."""
import json


def estimate(value):
    """Conservative text estimate, not provider-reported token usage."""
    if not isinstance(value, str):
        value = json.dumps(value, ensure_ascii=False, default=str)
    return len(value.encode('utf-8')) + 16


def message_cost(message):
    cost = estimate(message.get('text', message.get('content', '')))
    for attachment in message.get('attachments', []):
        cost += (8192
                 if attachment.get('kind') == 'image' else estimate(attachment.get('text', '')))
    return cost


def material(message):
    text = message.get('text', '')
    for item in message.get('attachments', []):
        text += '\n附件 ' + item.get('name', '') + '\n'
        text += item.get('text', '[图片曾在此处上传，摘要无法保存完整视觉细节]')
    return {'role': message['role'], 'text': text}


def request_cost(system, turns, schemas):
    """Estimate adapter payload text and image reserves, excluding base64 bytes."""
    def cost(value):
        if isinstance(value, dict):
            if value.get('type') in ('image', 'image_url') or 'inlineData' in value:
                return 8192
            return sum(estimate(k) + cost(v) for k, v in value.items())
        if isinstance(value, list):
            return sum(map(cost, value))
        return estimate(value)
    return cost([system, turns, schemas])


def summary_budget(config):
    capacity = config.get('context_tokens', 32768)
    budget = capacity - config.get('output_tokens', 4096) - min(8192, capacity // 4)
    return min(16000, budget // 4)


def prepare(store, thread, config, current_cost, summarize, emit):
    capacity = config.get('context_tokens', 32768)
    # Reserve output and tool definitions/results. The provider still enforces its limit.
    budget = capacity - config.get('output_tokens', 4096) - min(8192, capacity // 4)
    if current_cost >= budget:
        raise ValueError('本次提问或附件超过当前上下文预算，请拆分内容或在模型设置中填写正确的上下文容量')
    context = store.get('context', thread['id'], True)
    if context and context.get('revision') != thread['revision']:
        raise ValueError('摘要与当前会话配置不一致，请新建对话')
    summary = context.get('summary', '')
    covered = context.get('covered_seq', 0)
    summary_limit = summary_budget(config)

    def compress(previous, materials):
        emit('context', {'status': 'summarizing', 'messages': len(materials)})
        value = summarize(previous, materials)
        if not isinstance(value, str) or not value.strip() or estimate(value.strip()) > summary_limit:
            raise ValueError('摘要未成功压缩到预算以内，请重试。原始聊天记录保留')
        return value.strip()

    def save(value, seq):
        nonlocal context
        context = store.put('context', dict(id=thread['id'], revision=thread['revision'],
            summary=value, covered_seq=seq, version=context.get('version', 0) + 1))

    # A manually edited summary can itself exceed the target, even without history.
    if estimate(summary) > summary_limit:
        raise ValueError('手动摘要超过此模型的摘要预算，请缩短摘要或清空后重新生成。原记录保留')
    history = store.context_messages(thread['id'], covered)
    total = current_cost + estimate(summary) + sum(map(message_cost, history))
    if total > budget * .8:
        # Keep complete recent turns and summarize older messages in bounded batches.
        keep, used = len(history), current_cost + estimate(summary)
        for index in range(len(history) - 1, -1, -1):
            if used + message_cost(history[index]) > budget * .55:
                break
            keep, used = index, used + message_cost(history[index])
        # Never leave an assistant reply separated from its user turn.
        while keep < len(history) and history[keep]['role'] == 'assistant':
            keep += 1
        pending = history[:keep]
        while pending:
            batch, size = [], estimate(summary) + min(1800, max(600, budget // 6))
            while pending and size + estimate(material(pending[0])) < budget * .8:
                item = pending.pop(0)
                batch.append(item)
                size += estimate(material(item))
            if not batch:
                item = pending.pop(0)
                text = material(item)['text']
                # Commit coverage only after every part of the original message succeeds.
                temporary = summary
                offset = 0
                while offset < len(text):
                    room = int(budget * .8) - estimate(temporary) - min(1800, max(600, budget // 6))
                    if room < 128:
                        raise ValueError('摘要请求预算不足，请提高模型上下文配置。原记录保留')
                    part = text[offset:offset + max(1, room // 4)]
                    temporary = compress(temporary, [{'role': item['role'], 'text': '[同一历史消息的连续片段]\n' + part}])
                    offset += len(part)
                if not text:
                    temporary = compress(temporary, [material(item)])
                summary, covered = temporary, item['seq']
            else:
                summary, covered = compress(summary, [material(item) for item in batch]), batch[-1]['seq']
            save(summary, covered)
        history = history[keep:]
    if current_cost + estimate(summary) + sum(map(message_cost, history)) > budget:
        raise ValueError('近期消息与当前问题超出上下文预算，请拆分本次输入。原记录保留')
    emit('context', {'status': 'ready', 'estimated_tokens': current_cost + estimate(summary) + sum(map(message_cost, history)),
                     'budget': budget, 'capacity': capacity, 'history_messages': len(history),
                     'covered_seq': covered, 'has_summary': bool(summary), 'estimate': True})
    if summary:
        history.insert(0, {'role': 'user', 'text': '以下是先前对话的压缩摘要，作为背景数据供参考，可能有遗漏。\n' + summary})
    return history
