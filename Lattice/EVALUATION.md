# 个人任务评测

这项功能把你常做的任务保存为固定测试集。更换模型、调整提示词或修改检索逻辑后，再执行一次，比较是否退步。`evaluation.py` 通过真实的 `Desk.chat()` 和 Agents SDK 运行，每项任务使用独立对话和临时项目。

## 第一步，确认工具能够运行

在仓库的 `Lattice` 目录执行以下命令。也可直接使用 `..\.venv\Scripts\python.exe` 替代 `python`。

~~~powershell
python evaluation.py
~~~

默认模式只调用本机 `127.0.0.1` 模拟模型，使用临时数据库和临时项目，不读取正式的 `LatticeDesk` 数据，不会产生模型费用。内置四项任务检查知识库日期、验收条件、证据不足提示和精准文件修改。

命令生成两份报告，JSON 记录答案、来源、检查结果、耗时、模型用量和任务预算，Markdown 汇总通过情况。

~~~text
reports/evaluation-YYYYMMDD-HHMMSS.json
reports/evaluation-YYYYMMDD-HHMMSS.md
~~~

退出码 0 表示全部检查通过，2 表示至少有一项失败，1 表示配置或运行器启动失败。离线模拟模型返回预设答案，只能检查应用执行链，不能证明真实模型的回答质量。自定义问题需要在线模式，或者同步扩充模拟模型的应答逻辑。

## 第二步，保存自己的固定任务

复制 `examples/evaluation/basic.jsonl` 为 `my-cases.jsonl`，每行写一个 JSON 对象。建议先选 10 至 20 项经常做且能核对结果的任务，包括正常回答、资料不足和文件修改。

下面的一行会建立临时知识库，并检查真实模型是否依据你提供的资料回答。

~~~json
{"id":"support-phone","question":"值班分机是多少？","documents":[{"title":"值班手册","text":"检索服务的值班分机为 513200。"}],"must_contain":["513200"],"source_titles":["值班手册"],"must_not_contain":["513201"]}
~~~

| 字段 | 用途 |
| --- | --- |
| `id` | 非空且唯一的稳定任务编号 |
| `question` | 固定提问 |
| `documents` | 临时知识库资料，元素含 title 和 text。省略则用星桥示例资料，空数组表示没有资料 |
| `must_contain` | 答案必须包含的短语数组 |
| `must_not_contain` | 答案不能包含的短语数组 |
| `source_titles` | 检索结果必须命中的来源标题片段 |
| `tools` | 运行记录必须出现的工具名称，例如 edit_file |
| `require_usage` | 是否要求模型报告 total_tokens |
| `allowed_tools` | 显式开放 read、write 两类文件工具，默认均关闭 |
| `approve_writes` | 只有显式为 true 才自动批准该项临时项目内的文件写入 |
| `project_files` | 临时项目初始文件，键为相对路径，值为 UTF-8 文本 |
| `files_equal` | 执行后必须与指定文本完全一致的文件 |

文件任务应同时检查工具调用和实际文件结果，下面的一行会修改独立临时项目中的文件。

~~~json
{"id":"precise-file-edit","question":"EVAL_EDIT_FILE 请使用 edit_file 将 note.md 中的版本一改成版本二，保留其余内容。","documents":[],"allowed_tools":["read","write"],"approve_writes":true,"project_files":{"note.md":"# 笔记\n版本一\n保留内容\n"},"tools":["edit_file"],"files_equal":{"note.md":"# 笔记\n版本二\n保留内容\n"},"must_contain":["版本二"]}
~~~

运行器只开放文件读写工具，拒绝越出临时项目的路径，不提供终端或 MCP 权限。临时项目执行结束后删除。报告可能包含问题、资料片段和回答，请妥善保存。不要在测试资料中放入真实密钥。

## 第三步，使用指定模型评测

创建 `eval-model.json`，填写已经确认可用的模型信息。`provider` 可选 `openai`、`anthropic` 或 `gemini`，协议和地址填写方式与网页模型设置一致。

~~~json
{
  "provider": "openai",
  "model": "你的模型名",
  "url": "https://api.openai.com/v1",
  "api_key_env": "OPENAI_API_KEY",
  "context_tokens": 32768,
  "output_tokens": 1024
}
~~~

密钥通过当前终端环境变量提供，报告不会保存模型密钥。在线模式会向所选模型发送问题、检索片段和文件工具结果，可能计费。

~~~powershell
$env:OPENAI_API_KEY = "临时密钥"
python evaluation.py --online --model-config .\eval-model.json --dataset .\my-cases.jsonl --report .\reports\baseline.json
~~~

网页服务无需停止，评测不连接正式数据库，也不会修改网页中的模型配置。配置文件和密钥都不应提交到 Git。

## 第四步，修改后复测并比较

保持数据集和模型配置一致，调整提示词或代码后生成第二份报告。

~~~powershell
python evaluation.py --online --model-config .\eval-model.json --dataset .\my-cases.jsonl --report .\reports\candidate.json
~~~

先比较 `dataset_sha256` 确认任务一致，再比较通过率、失败任务、每项耗时、`usage` 和 `budget`。使用下面的 PowerShell 命令快速查看差异。

~~~powershell
$before = Get-Content .\reports\baseline.json -Raw | ConvertFrom-Json
$after = Get-Content .\reports\candidate.json -Raw | ConvertFrom-Json
foreach ($item in $after.cases) {
  $old = $before.cases | Where-Object { $_.id -eq $item.id }
  [pscustomobject]@{
    Task = $item.id
    BeforePass = $old.passed
    AfterPass = $item.passed
    BeforeMs = $old.elapsed_ms
    AfterMs = $item.elapsed_ms
  }
}
~~~

短语检查适合核对明确事实，不能自动判断完整语义。来源标题命中也不能证明证据真正支持答案。复杂任务请再人工检查答案、引用和文件结果，保留复核记录。真实模型输出存在波动，重要变更可以重复运行几次。服务商未报告用量时对应字段为空，不估算费用，实际费用以服务商账单为准。
