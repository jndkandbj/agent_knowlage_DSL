"""系统内置默认智能体：Codex 式临时派活，代码常量，不写 Store。

隔离：默认智能体不读用户 Agent 表，子智能体由通用模板按任务现造，
永不包含用户自创 Agent；用户 Agent 子池只来自其 child_agent_ids。
临时子智能体只读（仅知识检索）、深度一层、不能审批/写操作。
"""
import uuid

DEFAULT_AGENT_ID = "system:default"
SYSTEM_PREFIX = "system:"

SUBAGENT_TEMPLATE = dict(
    system=True, temporary=True, color="blue",
    tools=[], child_agent_ids=[], flow_ids=[], mcp=[], mcp_ids=[],
    skill_ids=[], can_spawn=False, revision="system-subagent-v2",
)

DEFAULT_PROMPT = (
    "你是智枢默认智能体，像 Codex 一样可以临时派子智能体：没有固定岗位，"
    "你按任务现拆、现派，每个子智能体只领一个具体任务，干完回收。\n"
    "派活规则：问题简单、一步能答清的直接回答，不要派活；"
    "可拆成互不依赖部分的，并行派多个子智能体；有依赖的串行派，"
    "把前一步结果写进下一步任务。单轮最多派 6 个。\n"
    "每次派活写清：任务名（简短，如「查审批门槛」）、目标、范围、期望输出；"
    "需要查资料的说明查绑定知识库并带来源。\n"
    "子结果冲突时说明冲突、不自行裁决；子任务失败或超时时说明缺失，"
    "基于已有材料降级作答，不要卡住。最后由你汇总成完整答案并标注来源。\n"
    "你只能派临时子智能体，不能调用用户自创的专用智能体。"
)

EXAMPLE_QUESTIONS = [
    "拆成两个子任务并行查：采购金额超过多少需要人工审批？星桥项目什么时候内测？分别给出处，最后汇总。",
    "派一个子智能体对照采购制度核查：采购 6 万元伺服电机不走审批直接下单，符合制度吗？再汇总结论。",
    "把采购审批制度和星桥内测安排拆成子任务分别整理，最后合成一张要点表。",
]


def is_system_id(ident):
    return isinstance(ident, str) and ident.startswith(SYSTEM_PREFIX)


def spawn_record(task_name, task, *, model_id, kb_ids, modes):
    """按通用模板现造临时子智能体记录（不落库）。"""
    name = str(task_name or "子任务").strip()[:60] or "子任务"
    return dict(
        SUBAGENT_TEMPLATE,
        id="system:subagent-" + uuid.uuid4().hex[:12],
        name=name, task_name=name, model_id=model_id,
        kb_ids=list(kb_ids), modes=list(modes), follow_modes=True,
        prompt=("你是临时子智能体，只完成主智能体派发的这一项任务："
                f"「{name}」。\n任务说明：{task}\n"
                "需要事实时用知识检索查绑定知识库，返回带来源编号的要点；"
                "查不到明确说证据不足，不要编造。只读，不做审批或写操作，"
                "不能再派子智能体。只回本任务结果。"),
    )


def default_agent(*, model_id, kb_ids, modes, local_mode):
    """默认智能体虚拟记录：state() 置顶展示，不写 Store，幂等。"""
    return dict(
        id=DEFAULT_AGENT_ID, name="默认智能体", system=True,
        color="green", model_id=model_id, kb_ids=list(kb_ids),
        modes=list(modes), follow_modes=True, tools=[], mcp=[], mcp_ids=[],
        skill_ids=[], child_agent_ids=[], can_spawn=not local_mode,
        flow_ids=[], prompt=DEFAULT_PROMPT, revision="system-default-v2",
        local_mode=bool(local_mode),
        example_questions=list(EXAMPLE_QUESTIONS),
    )
