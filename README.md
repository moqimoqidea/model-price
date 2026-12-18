# model-price

一个 [Agent Skill](https://agentskills.io/)：查询和对比主流大模型的官方介绍、主要用途、
主打能力、规格、服务方式与官方价格，并扫描各渠道的价格目录及官方发布来源，报告模型公布、
开放状态、上新下架、计费方式和价格变化。单模型查询先介绍模型能力，再对比各渠道；增量报告也会为真正
发生变化的模型先列用途与主打能力，便于判断新旧模型的定位变化。

面向人的说明在这个文件；面向 Agent 的执行规则在 [SKILL.md](SKILL.md)，
改代码用的项目结构与约束说明在 [AGENTS.md](AGENTS.md)。

新增独立的 [多渠道性能测试](performance/README.md)：比较同模型在不同渠道的 TTFT、
输出 TPS、长输入和实际缓存命中，支持 Chat Completions、Responses、Anthropic、Gemini
流式解析。先提供 DeepSeek、百炼、腾讯与方舟的厂家配置；密钥只读环境变量，百炼同时读取
`DASHSCOPE_WORKSPACE_ID`。先 Hello 预检，再对每个渠道做一次密度校准，让“10K 输入”就是实际发出去的
10K；报告逐渠道写出真实请求的模型 ID 与响应返回的模型。随后做短输出、3 次重复的小测试；默认不跑昂贵的
完整长上下文矩阵。原有公开价格命令保持无凭据。协议解析与文档适配不等同于实网验证，
其余渠道补齐鉴权与实测报告后再启用。

日报的更新核验、单次扫描、精简整理、分阶段投递及后续修复/提交流程统一维护在
[日报流程](references/daily-workflow.md)。个人提示词只需指定范围、时区、基线、
收件人与触发词；姓名和联系人 ID 不写入公共仓库。

仓库同时发布到两个地址：

- GitHub（`origin`）：https://github.com/moqimoqidea/model-price
- Gitee（`gitee`，中国大陆镜像）：https://gitee.com/moqimoqidea/model-price

## 支持的渠道

| 默认查询（国内） | 仅在明确提到时查询（海外） |
| --- | --- |
| 阿里云百炼、火山引擎方舟、腾讯云 TokenHub、百度智能云千帆、DeepSeek 原厂、月之暗面 Kimi、智谱 BigModel、MiniMax 原厂、小米 MiMo、快手可灵、蚂蚁大模型 | OpenAI、Anthropic、Google Gemini、xAI、Mistral AI、OpenRouter、Google Cloud Vertex AI、AWS Bedrock、Microsoft Azure Foundry |

蚂蚁大模型的渠道 id 为 `ant-ling`，读取官方人民币价目与下架文档，保留限时优惠价、
原价和优惠原文。同页的第三方平台报价归属各自渠道。当前独立模型介绍仍标记为
`not_found`；`delta` 另读[官方博客](https://developer.ant-ling.com/en/blogs/)中的模型发布，
保留公告自己的介绍与来源，研究权重发布不等于该渠道 API 已上架。

海外渠道又分两类：**模型原厂**（OpenAI、Anthropic、Google Gemini、xAI、Mistral AI）按模型名推断，
**聚合与云渠道**（OpenRouter、Google Cloud Vertex AI、AWS Bedrock、Microsoft Azure Foundry）
转售别家的模型，模型名说明不了它由谁承载，所以只在 `--include-overseas` 或显式 `--provider`
时查询——AWS 一次扫描要读两份公开价目（约 25 MB），无人指名时不该发生。

Mistral 的渠道 id 为 `mistral`，接入官方模型目录、价格、模型介绍、退役日期与新闻。
保留官方公布的 API ID 和别名，以及标准、Batch、Priority 和区域推理各档报价；促销价
与原价分别记录。OCR 按千页、转录按分钟、TTS 按百万字符收费，目录中未报价的 API
保持未定价。Mistral 托管的第三方模型使用该渠道自己的价格和介绍。新闻中的公开预览
API、将来发布的权重和受限测试对象分别按原文判断。

AWS 与 Azure 按区域定价，一个模型能有三十到四十个区的报价，而其中多数的金额完全相同。
这两家默认只读**美国第一个区**（AWS `us-east-1`、Azure `us-east`），并在记录里写明读的是
哪个区——一条没有区域的云价格是给不出场景的价格。模型在默认区没有报价时，读它能读到的
第一个美国区；连美国区都没有，才读厂商唯一给出的那个区。Google Cloud Vertex 的分组方式
不同：它的页面按自己的区域组（Global、US Multi-Region、EU Multi-Region 与具体区域）给出
价格，这些组就按区域原样记录。

token 计费按「元 / 百万 tokens」（海外为「美元 / 百万 tokens」）对齐；图片按张、视频按秒、
语音按万字符或小时、音乐按首、3D 按次、模型按请求次数等**按厂商自己写的计费单位原样记录**，
不换算成 token 价——厂商按张卖就是一张多少钱，换算出来的数没人收。峰谷时段按各平台官方
原文分别记录，不跨平台套用。

**不是只有 token 计费的模型才进目录。** 图片、视频、语音、音乐、3D、向量这些模型一并收录，
它们和语言模型一样有介绍、有上下架、有价格变化；一个模型一格里印了几档价（火山
「单图生成场景：≤ 261 万像素 0.30 / > 261 万像素 0.60」），就按档位分别列成几条报价，
不会被合并成一个数。厂商按积分计费的，记的就是积分并保留厂商自己的换算说明，不替它折成钱。

## 目录结构

```
.
├── LICENSE             # Apache License 2.0
├── SKILL.md            # Agent 加载的指令
├── AGENTS.md           # 给维护代码的 Agent：结构、不变量、改动落点
├── im/                 # 各即时通讯渠道的投递契约
│   └── dingtalk.md     # 钉钉的 dws 版本、纯文本入口与发送前检查
├── scripts/
│   ├── query_model_prices.py   # CLI 入口
│   └── model_price/            # 实现，价格 providers 与 descriptions 分离
├── tests/                      # unittest 测试
├── references/                 # schema 与来源维护笔记
├── agents/openai.yaml          # 平台特定的接口元数据
├── cache/                      # 运行时状态，不入版本控制
└── snapshots/                  # 运行时状态，不入版本控制
```

## 安装

**仓库根目录就是 skill 目录**，所以 skill 的安装名由克隆到的目标目录名决定。
将仓库克隆到任意工作目录，再按所用 Agent 宿主的说明将该目录添加到 skill 搜索路径，
或在该搜索路径中创建指向此仓库的软链接。

```bash
# GitHub
git clone https://github.com/moqimoqidea/model-price.git model-price

# Gitee（中国大陆可优先使用）
git clone https://gitee.com/moqimoqidea/model-price.git model-price
```

> **不要用复制的方式安装。** 仓库自带的更新检查需要一个配好 upstream 的 Git 工作副本；
> 复制出来的目录没有 `.git`，每次刷新都会报 `check_failed`（见下）。软链可以：更新逻辑会
> 先把路径解析到真实目录，再定位仓库。

维护代码的工作副本应保留上述两个远程。每次提交后将同一分支分别推送到
`origin` 和 `gitee`，避免两个入口的内容不一致。

## 用法

在仓库（或已安装的 skill 目录）下执行：

```bash
python3 scripts/query_model_prices.py compare MODEL --format message   # 跨渠道对比
python3 scripts/query_model_prices.py compare MODEL --provider aliyun   # 限定渠道，可重复
python3 scripts/query_model_prices.py compare MODEL --exact             # 只认官方精确 id
python3 scripts/query_model_prices.py compare MODEL --include-overseas  # 含海外渠道
python3 scripts/query_model_prices.py provider PROVIDER MODEL           # 单渠道查询
python3 scripts/query_model_prices.py provider ant-ling Ling-3.0-flash  # 蚂蚁大模型
python3 scripts/query_model_prices.py provider mistral mistral-large-4 # Mistral 官方 API
python3 scripts/query_model_prices.py list PROVIDER --prefix PREFIX     # 列模型 id
python3 scripts/query_model_prices.py delta --format message            # 全量扫描并与上次对比
python3 scripts/query_model_prices.py delta --include-overseas          # 全部 20 渠道，含海外官方新闻
python3 scripts/query_model_prices.py delta --provider mistral         # Mistral 目录、价格、退役与新闻变化
python3 scripts/query_model_prices.py delta --since yesterday           # 与昨天最后一份基线对比
python3 scripts/query_model_prices.py delta --since yesterday-first --timezone Asia/Shanghai --include-overseas  # 北京时间昨天最早一份，含海外
python3 scripts/query_model_prices.py delta --since last-month          # 与上个月最后一份基线对比
python3 scripts/query_model_prices.py delta --since 2026-09-19T23:59:59+08:00
python3 scripts/query_model_prices.py compare MODEL --format message --max-chars 2000
```

`--format message` 得到一条交给即时通讯发送方的普通消息（`delta` 默认就是它），
`--format json` 得到同样的数据，给需要解析而不是阅读的一方。`--max-chars`
只在目标渠道的上限与钉钉不同时才需要改（见「输出」）。渠道 id 见
[SKILL.md](SKILL.md#model-price)。

**要发 IM 就用 `--format message`。** 用户说「发给我」「发到钉钉/微信/飞书」或任何
走即时通讯的要求，都该出 message 格式，不必再等他补一句开关。默认是 `json`，
因为 `compare` / `provider` 的常见消费方是程序；`delta` 默认 `message`，因为它的
常见消费方就是聊天窗口。

真正投递前还要读目标渠道自己的契约。发钉钉时以
[im/dingtalk.md](im/dingtalk.md) 为准；那里集中维护 dws 最低版本、唯一推荐入口、
dry-run 判断标准、收件人核对和字符上限，其他文档不再复制这些易漂移的细节。

## 典型示例

常见问法对应的用法——人怎么问、该跑什么、报告里读哪一节：

| 你会怎么说 | 跑什么 | 报告里得到什么 |
| --- | --- | --- |
| 详细介绍一下 deepseek-flash 模型。 | `compare deepseek-flash --format message` | 开头的「模型介绍」：用途、主打能力、规格、异常生命周期状态与来源 |
| 比较 deepseek-flash 的能力定位、服务方式和各平台官方价格。 | `compare deepseek-flash` | 模型能力介绍，以及各渠道的模型 id、服务方式、地域与每个计费方案的金额 |
| 分析这一次所有渠道的模型变更。 | `delta --format message` | 「模型能力」＋标准模型价格＋渠道结论 |
| 和昨天相比，有哪些模型发生了变化？ | `delta --since yesterday` | 每个渠道与昨天最后一份成功基线的差异 |
| 和北京时间昨天最早一次相比，含海外渠道有哪些变化？ | `delta --since yesterday-first --timezone Asia/Shanghai --include-overseas` | 每个渠道与北京时间昨天最早一份成功基线的差异 |
| 和上个月相比，有哪些模型发生了变化？ | `delta --since last-month` | 每个渠道与上个自然月最后一份成功基线的差异 |

第一种问的是模型本身，所以报告把介绍放在价格之前；第二种问的是跨渠道口径差异，
所以重点是逐条列出的模型版本、服务方式与计费方案；第三种问的是「这次变了什么」，
所以它读遍所有渠道、与上次基线对比，只介绍真正有变化的模型。后两种问法的
扫描范围由是否包含海外渠道决定，对比基线可以选昨天最早、昨天最后或上个月最后一份。
这些结果要发到钉钉时都加 `--format message`（`delta` 已默认）。

## 输出

消息先说模型能做什么，再说要花多少钱：抬头是标题、时间与主题，紧接着就是「模型介绍」，
然后是结论、渠道明细、差异总结，最后才是峰谷时段原文与各渠道来源。不知道模型能做什么的
人，判断不了一个价格值不值。

```
模型价格对比
时间：2026-09-17 23:53（UTC+8）。
主题：deepseek-flash 在各渠道的价格与服务方式。

【模型介绍】
1. 阿里云百炼｜DeepSeek-V4.1-Flash（deepseek-v4.1-flash）。
   用途：面向代码与智能体的高吞吐模型。
   主打能力：文本生成、函数调用。
   来源：……
【结论】
……
【渠道对比】
1. 阿里云百炼｜DeepSeek-V4.1-Flash。
   模型：deepseek-v4.1-flash。
   服务方式：平台托管。
   地域：中国区。
   计费方案 1：闲时。
      - 输入：1 元/百万 tokens。
【差异总结】
……
```

**一个价格不止一个数时，另一个数也印出来。** 厂商做活动时不会只给一个数：阿里云给刊例价和一个折扣率，百度给活动名、原价和活动时间，Google 在同一个格子里给「限时至 12 月 31 日」和「1 月 1 日起的新价」。这些都会跟在金额后面一起显示：

```
- 输入（Batch Chat)：6 元/百万 tokens（原价 12，5 折）。
- Input price：0.75 美元/百万 tokens 至 2026-12-31（原价 1.50）。
```

`原价` 是这个价所折减的那个价，`5 折` 是厂商自己印的折数（`0.5` 是五折，不是「0.5 折」），`至` 是当前价有效的最后一天。**三者都只在厂商写出来的地方读**：不会从两个数字反推折扣率，不会把厂商的原话当成日期，也不会拿别的渠道的口径套过来。

厂商把促销写在价格表旁边的文字里、没写进任何一列时，那句话会原样带到模型下面，价格仍是当下实际计费的那个：

```
1. OpenAI｜gpt-5.6-sol。
   价格说明：GPT-5.6 Sol’s promotional pricing is available at least through November 21, 2026.
   计费方案 1：standard；service_tier=standard；context_tier=short。
```

这么写是因为那句话说了字段说不出的东西——「至少到 11 月 21 日」不等于「11 月 21 日截止」，翻译成日期就是替厂商改了口径。只有句子里点名了某个模型，那句话才会挂到该模型上。

**两条长度上限，超了是总结，不是截断。** 默认扫描消息只展示标准价格；在这份
展示范围内，工具不会为了凑字数删掉条目或截断金额。一个渠道同时调整至少两个在架模型的
标准价格时，两栏都会按下面的规则合并为带官方链接的条目；这是默认展示方式，与超长处理无关。

- **模型介绍（summary）不超过 300 字。** 官方原文更长的照样完整留在记录里，只是打上
  `summary_needs_condensing` 标记，消息里那一行的标签会写成「用途（原文 N 字，超过 300 字
  上限，需先总结再发送）」。由真正发送的一方（Agent 或人）先把原文总结进 300 字再发。
- **整条消息不超过 `--max-chars`**（默认 3000 字符，给投递和最后编辑留出余量——渠道只
  会越来越多，而一条消息得始终是一条消息）。超了照样渲染完整报告，只在末尾补一行，写明超了
  多少字、发送前需总结压缩到哪里，并点名不许丢的东西：标题、渠道状态与已展示的全部金额。

触发时就是这个样子（照抄真实输出）：

```
   用途（原文 302 字，超过 300 字上限，需先总结再发送）：Qwen 新一代原生全模态模型，……
（中间是完整的报告，一段都没少）
本消息 4396 字，超过 3000 字上限 1396 字；发送前需总结压缩到 3000 字内，保留标题与渠道状态，已展示的金额不截断
```

价格报告命令不调用模型、也不带任何凭据，所以它只负责量出超限并把话说明白，「取重点写短」这一步
交给发送方。发送方可以按 `references/reporting.md` 的 digest 规则写一份更短的投递稿：
正文省略介绍散文、逐条名单与来源 URL，但已展示的金额与 ID 不截断，名单要标明是代表，
交付说明记录取舍。
`--max-chars` 只在目标渠道的上限与钉钉不同时才需要改。

**扫描一次，离线整理。** `delta --save-payload 路径` 在输出消息的同时保存完整 JSON，
已有文件会被拒绝覆盖。之后可反复离线渲染，不访问来源、不更新代码、不写缓存或基线：

```bash
python3 scripts/query_model_prices.py delta --require-current \
  --since yesterday-first --timezone Asia/Shanghai --include-overseas \
  --format message --save-payload cache/reports/RUN_ID/scan.json
python3 scripts/query_model_prices.py render cache/reports/RUN_ID/scan.json \
  --introductions cache/reports/RUN_ID/introductions.json
python3 scripts/query_model_prices.py render cache/reports/RUN_ID/scan.json --notes
```

`RUN_ID` 每次取新值。发送方根据该次官方原文写简短中文介绍；`introductions.json`
以渠道和完整模型 ID 指定介绍，只能替换用途、关键能力与规格的叙述。
金额、条件、变化原因、生命周期、来源、渠道状态和基线仍由原始结果渲染，原始 JSON 保持完整。
正文超预算时，发送方可只保留本次变化涉及的主要价格档位，其余档位注明「其余 N 档见目录」；
凡已展示的金额、单位与条件都不截断。
`--notes` 不渲染正文，只输出来自同一份 JSON 的交付说明：正文只计数、未点名的渠道及其原因、
来源覆盖缺口、逐渠道基线。
同一渠道相同的介绍缺失说明合并一次并列出全部 ID，显示名与 ID 相同时只写一次。
工具检查摘要的范围、字段和长度；摘要是否忠实于原文仍由发送方核对。
字段和整理规则见 [报告准备](references/reporting.md)。不必为 JSON、消息或进一步精简重跑扫描，
也不应再向用户追问是否“再压一档”。

**delta 的正文依次是「模型能力」「模型价格」「渠道结论」**，抬头仍为「模型价格自动检测」。
模型能力按渠道组织，并标明实际变化：【新增上架】、【目录下架】、【价格调整】、
【计费模式新增】、【计费模式移除】、【替代模型更新】以及退役公告、日期、状态和时间节点变化。
同一模型同时发生几种变化就同时标明，不能因为它仍在架就写成新上架。
模式变化会列出模式名称和条件，公告变化会列出事实与该渠道的官方来源。
「模型价格」的目录报价只展示在架模型的标准方案；单模型的上下文档位及金额仍分别保留。
新上架但未公布价格的模型进入「新增模型」，标为「价格未知」。fast、flex、batch 等方案
的金额保留在 JSON 与历史基线中，不进入默认消息；模式增删仍会在模型能力中说明。
渠道结论列出渠道总数、变化数量，以及参与对比的每个渠道的状态与变化数量，只有公告或替代模型变化的渠道也算有变化；
无法完成对比的渠道在正文只计入「N 个本次未纳入」，不列名称——名称、原因、覆盖缺口与逐渠道基线
由 `render --notes` 输出到交付说明。公告读取失败不能归为完全无变化。正文只保留一行「对比基线：<时间>」，
各渠道基线不同时写最早与最晚范围。结论
不重复打印渠道概览、定价来源列表或 Skill 更新检查。
活跃是新上架模型的默认事实，因此消息不重复输出“生命周期：在用”；预览、旧版、已下线
或官方未说明等会影响判断的状态仍会显示。

**多个模型调价时，两栏都合并成一条。** 同一渠道至少两个不同在架模型的标准价格发生变化，
「模型能力」和「模型价格」各写一条【价格调整】，列出完整模型 ID、模型数、标准价格变化项数，
以及该渠道的官方 HTTPS 目录页面；逐项金额和条件请读者到该页面查看。
合并不取决于消息是否超长，也不跨渠道合并。只有价格变化的模型不重复介绍；
同时发生模式增删、替代模型更新或公告变化的模型仍单独说明这些事实。
新上架模型、标准模式增删的价格以及单模型多档调价继续详细展示。
JSON 和历史基线仍保留完整金额与条件，不能为了简短修改原始数据。

**OpenRouter 只报上架与能力，不报价格。** 它把请求转售给它自己选中的上游端点，
目录价随路由和端点促销天天变动——这种变动对读者没有可执行的信息量，只会把日报撑长。
所以 `delta` 对它只比较和展示四件事：上架了哪些模型、下架了哪些模型、官方公告的到期或
退役信息、以及该渠道自己的模型能力介绍。价格与计费方式的变动根本不进入对比：只有价格
变动的日子该渠道显示「无变化」，`changes` 里没有 `price_changes`、`offers_added`、
`offers_removed`，`reports_price_movements` 为 `false`，消息的「模型价格」不出现该渠道，
渠道结论也不计它的价格变化项。消息与 JSON 一致：任何后续环节都不得再为它展开、总结或
重新计数出一条金额。新上架模型按「新增上架」展示其模型 ID、官方介绍与来源，不展示其费率。

价格仍然照常读取并归档：历史基线保留完整目录，`compare`、`provider` 这类点名查询仍然
显示 OpenRouter 的报价——那是关于某一个模型的问题，不是每日全渠道基线对比。
这条规则来自适配器自己声明的策略而非渠道名字：任何照常公布价格变动的渠道仍照常上报。
详见 [SKILL.md](SKILL.md) 中 `delta` 的规则与 [schema.md](references/schema.md)。

**官方公布与 API 上架分开监控。** 模型可能先在博客、研究公告或能力文档公布，过一段时间
才进入价格目录。`delta` 现在独立读取这些来源；即使价格目录没有变化，新公布的模型也会
进入「模型能力」，带官方介绍、公布时间、开放原文和来源。首次启用发布监控时标为
【官方公布·首次收录】，不会把之前已经发布的模型说成今天刚发布；以后新增的记录标为
【新增公布】，开放对象、公告报价和同名目录条目的变化也分别报告。历史对比缺少公告基线时，
仍展示一次首次收录事实，同时明确说明缺少所选历史，避免升级时漏掉已发现模型。

报告区分价格目录状态与开发者、普通用户的开放状态。目录出现一个价格不代表所有人都能用；
未匹配到同名价格条目也不代表 API 关闭。只公布名称、没有可读取能力说明的模型仍会列出，
介绍明确标为未找到。公告所写的价格在「模型价格」中另列为「公告报价」，保留公布时的全部
适用条款，不混入当前目录的计费方案。未公布或未能解析的价格显示未知。

例如 [Gemini 4 Argon](https://blog.google/innovation-and-ai/models-and-research/gemini-models/gemini-4-argon/)
已公布并向受信任的网络防御者逐步开放，开发者和普通用户仍待开放。公告给出的首发期输入/
输出价为每百万 tokens 2/10 美元，首发期后为 4/20 美元，两组分开保留；不会根据“缓存输入
优惠 95%”反算缓存价，也不会把“至少持续到某日”写成确切截止日。

发布监控覆盖各渠道已登记的官方来源，不等于搜索全网：新闻来源读取最近 90 天内的文章，
当前能力目录没有日期限制；已收录记录不会因滚动索引删掉旧链接而消失。第三方托管渠道
只接受该渠道自己的发布证据；OpenRouter 保持模型目录监控，不把原厂研究公告当成上架。
新闻正文、公开接口或目录不可读时会明确报告来源失败并保留历史。单模型查询及 `list`
仍以价格目录为入口，公告发现属于 `delta`。各渠道的核查发现与边界见
[发布来源核查](references/announcement-audit.md)，来源维护规则见
[source-notes.md](references/source-notes.md#model-announcements)。

同一渠道的博客、官方更新页和能力目录会独立读取；其中一处失败，其余可读发布仍会展示，
但不会推进公告历史。智谱还读取 Z.ai 官方更新页及已核验的 GLM Legal 测试申请文章；
Z.ai 尚无可读的博客总索引，未在更新页或目录出现的其他独立文章仍需登记其官方链接。

**退役时间单独监控。** `delta` 每次重新读取各渠道可公开访问的官方下线公告或模型目录，
把公告新增、公告日期修订、停止新购（EOM）、自动切换和服务下线（EOS）到点列为变化。
公告与价格各有独立状态和历史；其中一个来源失败时，不会把另一个结果抹掉。
公告只以图片发布、没有可读名单的批次会如实标注为“仅图片公告、无可读模型名单”，
不会让该渠道其余公告整体失效。同名模型在不同托管渠道按各自公告处理。Google Gemini 的关停日期是“最早可能日期”，
到点仍需官方确认实际是否下线；官方表格中的灰色行则明确表示已下线。xAI 等渠道的旧 ID 可能自动转发并改按新模型计费，
因此不能把退役一概说成旧 ID 已不可用。智谱的模型页有零散的下线提示，MiniMax 的
Legacy Models 表只说明旧版状态；没有公布日期的条目不会被补造 EOS。已到期且明确的
官方 EOS 即使价格表仍保留也会停止展示该模型价格，未来计划不会被说成已停服。
公告事实和证据现在归入「模型能力」中的对应渠道、对应模型，不另设退役段落。
【目录下架】只表示从所监测的目录移除，不等同于 API 停服。各官方来源和适用范围见
[references/source-notes.md](references/source-notes.md)。

核对各供应商当前官方下架证据，可运行
`python3 scripts/audit_model_retirements.py`；用 `--provider PROVIDER` 限定一家，
`--timezone Asia/Shanghai` 指定无时区日期的判断日。脚本不写缓存或历史，JSON 中逐条保留
模型原始 ID、官方来源 URL、日期、替换方式和截至检查时是否有确切下架证据。

核对所有登记价格源的当前解析契约与覆盖度，可运行
`python3 scripts/audit_sources.py`；用 `--provider PROVIDER` 限定一家。脚本只读，不写缓存、
快照或基线，输出每个渠道的模型数、有报价模型数、报价项数和价格条数；解析失败、空目录或
只解析到模型却没有报价时会以非零状态退出，适合定时提前发现官方页面改版。

**回溯对比。** 每次成功扫描都会按渠道留下带时间戳的历史，目录未变也照常归档。
`--since yesterday` 取昨天最后一份，`--since yesterday-first` 取昨天最早一份成功基线，
`--since last-month` 取上一个自然月最后一份。相对日期默认按运行机器的时区计算；
要求北京时间时加 `--timezone Asia/Shanghai`，同时固定报告的扫描时间为北京时间。
`YYYY-MM-DD` 日期（如 `2026-09-19`）取当天最后一份；ISO 日历时间戳取不晚于该时刻的最后一份，
适合在已知发布时间之前取基线。时间戳不带时区时，按本次扫描的时区解释。
某渠道没有匹配历史时会明确报 `baseline_not_found`，不会偷换成其他日期；但本次成功结果
仍会归档，供之后对比。

每个渠道最多保留 1000 份基线。裁剪前先为最近三个月的每一天保留当天最后一份，
再保留当天最早一份，最后用最新扫描填满剩余名额：既保住“昨天最早/最后”的回溯锚点，
也防止高频调度无上限增长。
旧版的 `snapshots/<provider>.json` 仍能直接参与对比，并在下一次成功扫描时自动迁入历史；
无法解析的旧基线会移入 `snapshots/rejected/`，不再每轮重复读取。

**消息正文不是 Markdown 文档。** 报告里一个 Markdown 记号都没有：层级靠编号与
缩进，段落之间空行分隔，每条来源 URL 都写在行尾，避免即时通讯客户端重新解释正文。
展示来源时必须使用以 `https://` 开头的完整地址，方便用户直接点开。
这只定义报告本身；具体发送通道、兼容版本和验证方式属于渠道契约。钉钉的唯一维护点是
[im/dingtalk.md](im/dingtalk.md)，发送方必须先读它，不能凭相似命令猜测等价行为。

**定时任务。** `delta` 读遍各渠道后如果全都没有变化，只输出标题与渠道结论
（如「9 个渠道共 312 个模型，全部无变化。」和渠道名称），不用每天重复目录。

模型介绍严格对应托管渠道与模型 ID：腾讯云模型用腾讯云说明，OpenRouter 模型用
OpenRouter 说明，同名模型在不同渠道分别保留介绍；不再优先或回退到模型原厂，
也不跨渠道合并介绍。某渠道没有可读取的独立介绍就明确说明缺失。
介绍与价格是相互独立的数据源：介绍优先读取该渠道官方 Markdown，其次读取公开结构化
接口，最后才解析官方 HTML。某个介绍页失效不会影响价格结果；报告会如实标记“未找到
官方独立介绍”或“介绍来源读取失败”。腾讯云 TokenHub 的详情需要登录，因此使用仓库内
的 `scripts/model_price/descriptions/data/tencent-models.json` 镜像，镜像未覆盖的模型同样
会明确标注，不会根据模型名臆测能力。

更新腾讯镜像时，先从已登录的模型广场导出卡片 JSON，再执行
`python3 scripts/update_tencent_model_mirror.py CAPTURE.json`。脚本会校验必填字段与
生命周期，并从公开模型目录补齐 API id 别名；无效或相互冲突的镜像不会被运行时读取。
也支持完整的控制台元数据采集：保存 `model_cards`、`catalogue_total`、逐模型的
`capability_sets` 和可读取的 `generation_configs`，仅包含官方模型资料，不导出账号、
个人额度或 API key。脚本检查卡片总数和能力采集完整性，按实际 API id 分别保存规格、
输入输出模态、能力、协议及 API 示例；同名但 id 不同的自部署和原厂直供模型各自保留。
完整元数据保留在 JSON 的 `console_metadata`，消息只显示规格与能力，不打印示例代码。
旧格式仍可导入。字段说明见 [JSON schema](references/schema.md#tencent-console-mirror)。

## 隐私与发布

公共文档使用仓库相对链接，个人收件人、联系人 ID、回执和本机路径只放在本地运行记录中。
异常进入报告前统一脱敏，旧扫描结果离线渲染时也会清理诊断中的凭据和个人信息；
价格、计费条件、公开来源及失败状态保持不变。腾讯镜像的两种导入格式均拒绝凭据、
账号和联系方式，官方 API 占位符示例仍可保留。

本地扫描 JSON 的版本核验信息有意保留安装目录，不应未经检查直接对外分享。
私有环境文件、浏览器网络导出及密钥容器已加入忽略规则；已跟踪文件仍需核对暂存差异。
检查范围、历史记录边界和防护方式见 [隐私说明](references/privacy.md)。

## 网络读取

一次运行内，同一官方文档只下载一次，整份目录也只解析一次；`delta` 的“强制刷新”表示
绕过上一次运行的磁盘缓存，不表示按模型重复请求同一页面。请求统一使用指定的 Chrome 154/
macOS UA、浏览器提示和语言请求头，来源和请求类型决定 Referer 与请求上下文；同一主机的
请求至少间隔 1 秒，每轮最多 20 次，重定向也计入。
临时网络故障和限流最多尝试 3 次，按带随机扰动的指数退避等待，并尊重 `Retry-After`。
小米文档主机的静态 Markdown 会被边缘节点偶发返回 404（同一 URL 数秒后即可成功），
因此 `mimo.mi.com` 最多尝试 6 次并把 404 视为可重试；文件真被移除时，仍会在耗尽次数后报 HTTP 404。
边缘防火墙标记过的 403 属于边缘判定而非凭据拒绝，同样退避重试：Vercel 会在
`x-vercel-mitigated` 头里写 `deny`（直接拦截）或 `challenge`（安全校验页），只要该头出现就重试；
没有该标记的 403 仍是永久错误，立即失败。
HTTP 200 返回的 Vercel 校验页也会被识别，不会作为成功正文缓存。
持续限流、Cloudflare 校验页或过长的等待要求会停止该主机的本轮请求；其他渠道继续读取。
失败结果在本轮内复用为错误，下轮重新尝试；不会把它写成成功基线。

OpenAI 文档优先读取官方 Markdown；持续边缘拦截后，价格、退役和介绍共用官方
[Docs MCP](https://developers.openai.com/learn/docs-mcp) 备选通道，本轮不再逐页重复等待
同一拦截。协议初始化和文档读取也计入原有请求预算；备选通道不可用时明确报错，保留历史。
这条路径仅用 Python 标准库，不需要 API key 或额外安装。JSON 保留读取通道、抓取时间和
正文哈希；模型介绍兼容 Markdown 与 MCP 的不同结构，价格备注保留跨行的完整促销句。

腾讯目录、价格和退役索引改读官网自身使用的匿名文档接口，不依赖网页内嵌脚本。
OpenAI 公告直接访问官方规范地址，避免逐篇重定向。Google 公共文档设置匿名会话标记后若
发起登录跳转，会停止跳转，再用相同 UA 和本轮匿名会话重读公开页面；不登录、不读取浏览器
凭据、不持久化会话。只有明确只读且幂等的 POST 会重试。自更新的 Git 拉取使用相同浏览器
身份，并继承系统代理；临时网络故障同样采用指数退避。
完整策略见 [source-notes.md](references/source-notes.md)。

## 自更新

每次显式刷新（`--refresh`，以及天然刷新的 `delta`）之前，脚本会：

1. `git fetch` 配置的 upstream；
2. 用 `git diff <本地 HEAD>..<upstream> -- <本 skill 路径>` 判断这次远端变化**是否真的动了本 skill**；
3. 只有「确实动了本 skill」「能快进」「工作区干净」三条同时成立，才 `git merge --ff-only` 并用新代码重启。

任一条件不满足就继续用当前代码，并把结果写进报告里的 `skill_update`：
`updated` / `up_to_date` / `update_skipped` / `check_failed`，从不静默隐瞒。

日报投递使用 `delta --require-current`：要求实际安装目录工作区干净，快进到刚拉取的
上游提交并核对 HEAD，即使远端只改了大仓库中的其他目录也须一致。失败会在读取任何渠道
之前退出；核验路径、上游和提交号保留在扫描 JSON，消息正文不额外打印更新检查。

## 运行时状态

| 目录 | 内容 | 是否入库 |
| --- | --- | --- |
| `cache/` | 各渠道的目录与价格查询响应缓存，有效期 3 小时 | 否 |
| `snapshots/` | 各渠道的带时间戳基线历史，供 `delta` 做上次或回溯对比 | 否 |

两者都是本地状态，但**目录本身必须存在**（脚本要往里写），所以各自带一个 `.gitignore`
只忽略内容、保留目录，而不是在根 `.gitignore` 里排掉整个目录。

## 开发

```bash
python3 -m unittest discover -s tests    # 全量测试，离线
python3 scripts/query_model_prices.py --help
```

CI 在 GitHub Actions 上以 Python 3.9 和 3.13 跑同一套离线测试。

改动前请读 [references/source-notes.md](references/source-notes.md)（来源与解析维护要点）；
消费 JSON 输出时读 [references/schema.md](references/schema.md)。解析按内容识别，
不硬编码模型名白名单；新增渠道只需在 `providers/` 加一个模块并在
`providers/__init__.py` 登记。

## License

个人仓库，未特别说明的内容默认保留所有权利；引用的第三方资料以其原始来源许可为准。
