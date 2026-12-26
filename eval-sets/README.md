# 金标准评测集（120 问）

用于验收「平台能不能答对客户的问题」，而不是只看「召回了什么」。

## 目录

| 文件 | 作用 |
| --- | --- |
| `corpus/*.md` | 10 篇仿真实企业制度，每条条款都带可核对的阈值、时限、责任角色 |
| `enterprise-policy-gold-120.jsonl` | 120 题：100 道有答案 + 20 道语料外（应拒答） |
| `corpus_docs.py` / `gold_items.py` | 语料与题库的单一来源 |
| `build_set.py` | 生成 Markdown 与 JSONL，并做三项自检 |
| `run_gold_eval.py` | 入库 → 导入 → 真实模型跑分 → 打印指标、写结果 JSON |

## 题目格式

```json
{"question": "标准付款账期是多少天？", "answer": "45 个自然日。",
 "facts": ["45 个自然日"], "document": "资金支付与账期管理办法",
 "source_ref": "第一条", "kind": "positive"}
{"question": "公司明年的营收目标是多少？", "kind": "negative"}
```

字段约定：

- `document` 可以是文档标题、文件名或 `document_id`，必须是租户内已入库的文档；解析不到会**整批拒绝**。
- `facts` 是自动评分的依据，**只写原子值**（`"40 分"` 而不是 `"质量 40 分"`）。
  标签与数字粘在一起时，模型多写一个「占」就会被误判未命中。
- `kind=negative`（或 `must_refuse: true`）表示语料外问题，只判「是否明确拒答」。
- 也支持 CSV：表头 `question,answer,facts,document,kind`，`facts` 用 `;` 或 `|` 分隔。

## 换成客户数据

1. 用客户真实文档替换 `corpus/`（Markdown 或先入库的任意格式）；
2. 按上面的格式写题库（可由业务专家标注，不要求与本文档同结构）；
3. 改 `run_gold_eval.py` 的 `--corpus` / `--file` / `--name` 后运行。

评分逻辑在 `backend/app/services/eval_suite.py`，不需要改。

## 注意

- 本目录的语料与题目是为验收构造的**仿真实**制度，不是客户资料。用它得到的指标不能外推到客户环境。
- 120 题约 3.3 分钟、约 13 万 tokens；更大的集建议走任务队列。
- 指标含义与口径见 `automation-results/ruopu/tmp/evidence/gold-eval.md`。
