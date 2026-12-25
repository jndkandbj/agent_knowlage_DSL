"""Conservative eligibility checks and ordered, durable workflow checkpoints."""
import ast
import copy
import threading


def eligibility(script):
    """Only deterministic preparation and top-level literal ask calls can replay."""
    try:
        tree = ast.parse(script)
        names = {'question'}

        def pure(node):
            if isinstance(node, ast.Constant):
                return isinstance(node.value, (str, int, float, bool, type(None)))
            if isinstance(node, ast.Name):
                return node.id in names
            if isinstance(node, ast.JoinedStr):
                return all(pure(x) for x in node.values)
            if isinstance(node, ast.FormattedValue):
                return pure(node.value) and (node.format_spec is None or pure(node.format_spec))
            if isinstance(node, ast.BinOp) and isinstance(node.op, ast.Add):
                return pure(node.left) and pure(node.right)
            if isinstance(node, ast.UnaryOp) and isinstance(node.op, (ast.UAdd, ast.USub)):
                return pure(node.operand)
            return False

        def call(node, name):
            return isinstance(node, ast.Call) and isinstance(node.func, ast.Name) and node.func.id == name

        def ask(node):
            if not call(node, 'ask') or any(k.arg not in ('agent', 'prompt') for k in node.keywords):
                return False
            if len(node.args) > 2:
                return False
            values = dict(zip(('agent', 'prompt'), node.args))
            for keyword in node.keywords:
                if keyword.arg in values:
                    return False
                values[keyword.arg] = keyword.value
            agent = values.get('agent')
            return (set(values) == {'agent', 'prompt'} and isinstance(agent, ast.Constant)
                    and isinstance(agent.value, str) and bool(agent.value.strip()) and pure(values['prompt']))

        for stmt in tree.body:
            if isinstance(stmt, ast.Assign) and len(stmt.targets) == 1 and isinstance(stmt.targets[0], ast.Name):
                target = stmt.targets[0].id
                if target in ('question', 'ask', 'print') or target.startswith('__'):
                    raise ValueError
                if not (pure(stmt.value) or ask(stmt.value)):
                    raise ValueError
                names.add(target)
            elif isinstance(stmt, ast.Expr) and isinstance(stmt.value, ast.Constant) and isinstance(stmt.value.value, str):
                continue
            elif isinstance(stmt, ast.Expr) and call(stmt.value, 'print'):
                if stmt.value.keywords or not all(pure(x) for x in stmt.value.args):
                    raise ValueError
            else:
                raise ValueError
        if 'result' not in names:
            raise ValueError
    except (SyntaxError, ValueError, RecursionError):
        return dict(eligible=False, reason='此脚本含任意 Python 操作、控制流或动态调用，保留普通运行方式，暂不支持安全续跑')
    return dict(eligible=True, reason='顺序调用脚本可复用已完成的 Agent 结果')


class Checkpoints:
    def __init__(self, record, persist, previous=(), retry_uncertain=False):
        self.record, self.persist = record, persist
        self.lock = threading.RLock()
        self.sealed = False
        self.index = 0
        self.previous = copy.deepcopy(list(previous))
        self.record['checkpoints'] = copy.deepcopy(self.previous)
        self.retry_uncertain = retry_uncertain

    def invoke(self, agent, prompt, call):
        with self.lock:
            if self.sealed:
                raise RuntimeError('工作流已结束')
            index = self.index
            self.index += 1
            old = self.previous[index] if index < len(self.previous) else None
            if old and (old.get('agent') != agent or old.get('input') != prompt):
                raise ValueError('工作流检查点与本次调用不一致，请重新运行')
            if old and old.get('status') == 'done':
                step = dict(old, reused=True)
                self.record['checkpoints'][index] = step
                self.persist()
                return step['output']
            if old and not self.retry_uncertain:
                raise ValueError('上次调用可能已经执行，请核对结果并明确确认重试')
            step = dict(index=index, agent=agent, input=prompt, status='pending')
            self.record['checkpoints'][index:] = [step]
            self.persist()
        try:
            result = call()
            if not isinstance(result, str) or len(result) > 200000:
                raise ValueError('Agent 结果须为 200000 字符以内的文本')
        except Exception:
            with self.lock:
                if not self.sealed:
                    step['status'] = 'uncertain'
                    self.persist()
            raise
        with self.lock:
            if self.sealed:
                raise RuntimeError('工作流已结束，本次结果未确认保存')
            step.update(status='done', output=result)
            self.persist()
        return result

    def seal(self):
        with self.lock:
            self.sealed = True
