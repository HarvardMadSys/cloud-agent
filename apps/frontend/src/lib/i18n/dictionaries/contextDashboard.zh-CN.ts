// The Chinese for `./contextDashboard.ts`. Only `./zh-CN.ts` imports it, so only
// readers of Chinese download it (see `../translate.ts`).

import type { contextDashboardEn } from './contextDashboard';

export const contextDashboardZhCN: Record<keyof typeof contextDashboardEn, string> = {
  'dashboard.selected': '请求详情',
  'dashboard.selected.providerTip':
    '服务商为这次请求报告的数字：缓存拆分是计费口径，不是更多内容。',
  'dashboard.browser.noMatch': '这一类里没有匹配的条目。',
  'dashboard.notRecorded': '未记录',
  'dashboard.notRecordedTip':
    '每次请求都会带上它，但这些运行没有测量过它：它们早于请求计量，或者直接连的是厂商自己的官方地址。这里不给它份额。',
  'dashboard.cat.system_prompt': '系统提示词',
  'dashboard.cat.tool_schemas': '工具定义',
  'dashboard.cat.user': '用户消息',
  'dashboard.cat.inject': '注入的内容',
  'dashboard.cat.skill': '技能',
  'dashboard.cat.summary': '压缩摘要',
  'dashboard.cat.assistant': '回答',
  'dashboard.cat.reasoning': '推理',
  'dashboard.cat.tool_calls': '工具调用',
  'dashboard.cat.tool_results': '工具结果',
  'dashboard.cat.other': '其他',
  'dashboard.cat.folded': '更早的条目（已合并）',

  'dashboard.tokens.title': 'Token 统计',
  'dashboard.tokens.basis': '圆环统计的是什么',
  'dashboard.tokens.recorded': '估算',
  'dashboard.tokens.recordedTip':
    '存下的文字按类别统计，每一项只算一次；再加上最近一次运行的请求发出的系统提示词和工具定义。都按字符数估算。',
  'dashboard.tokens.provider': '报告',
  'dashboard.tokens.providerTip':
    '各 Agent 每次运行报告的输入和输出之和，与每次运行用量行的数字相同。任务保留的内容每次请求都会再算一次。',
  'dashboard.tokens.recordedSub': '估算',
  'dashboard.tokens.providerSub': '报告',
  'dashboard.tokens.items': '{count} 项',
  'dashboard.tokens.recordedNote':
    '按存储文字估算；{turns} 次运行中已读取 {read} 次。不是账单，也不是某次请求实际发送的内容。',
  'dashboard.tokens.providerNote.one': '精确值，来自 Agent 对 {count} 次运行的报告。',
  'dashboard.tokens.providerNote.other': '精确值，来自 Agent 对 {count} 次运行的报告。',
  'dashboard.tokens.unreported': '此任务的 Agent 不报告 token 数，因此不显示。',
  'dashboard.tokens.notReported': '未报告',
  'dashboard.tokens.truncated': '部分存储记录被截短，估算偏少。',
  'dashboard.tokens.input': '输入',
  'dashboard.tokens.uncached': '输入（未走缓存）',
  'dashboard.tokens.cacheRead': '缓存读取',
  'dashboard.tokens.cacheWrite': '缓存写入',
  'dashboard.tokens.output': '输出（含推理）',
  'dashboard.tokens.cacheHit': '缓存命中 {pct}',
  'dashboard.tokens.cacheHitTip': '缓存读取占全部报告输入的比例，按所有运行合计。',
  'dashboard.tokens.speed': '{rate} tok/s',
  'dashboard.tokens.speedTip': '模型时间内每秒输出的 token 数。',
  'dashboard.tokens.none': '还没有任何记录。',
  'dashboard.tokens.failed': '无法加载报告的总计，稍后会自动重试。',

  'dashboard.timing.title': '耗时统计',
  'dashboard.timing.elapsed': '耗时',
  'dashboard.timing.reasoning': '思考',
  'dashboard.timing.text': '回答',
  'dashboard.timing.toolarg': '工具参数',
  'dashboard.timing.tools': '工具运行',
  'dashboard.timing.unsplit': '模型与运行框架',
  'dashboard.timing.overhead': '启动和收尾',
  'dashboard.timing.overheadTip':
    '每次运行在第一个记录事件之前和最后一个之后的时间。耗时包括这段时间，其他各项不包括。',
  'dashboard.timing.unsplitTip':
    '模型与运行框架：工具运行以外的时间，即模型处理请求，或包在模型外面的 agent 程序（运行框架）自己工作的时间。没有记录能把两者分开。',
  'dashboard.timing.noBlocks': '只有 Claude Code 的流带分块计时，从这个版本起才有。',
  'dashboard.timing.strip': '按顺序排列的执行时间',
  'dashboard.timing.stripBounded': '只画出最长的若干段，较短的已省略。',
  'dashboard.timing.counts': '{executions} · {tools}。',
  'dashboard.timing.unpaired': '{count} 次调用没有结果，也就没有时长。',
  'dashboard.timing.empty': '还没有带时间的事件。',

  'dashboard.window.title': '上下文窗口',
  'dashboard.window.latest': '最近观测到的请求',
  'dashboard.window.selected': '选中的请求',
  'dashboard.window.tokens': 'token',
  'dashboard.window.observedNote':
    '服务商为那次请求报告的输入，包含缓存读取和写入；不是此刻的窗口。',
  'dashboard.window.observedTrack': '观测值（报告）',
  'dashboard.window.observedAria': '窗口 {window} 中用了 {used}',
  'dashboard.window.free': '报告的窗口还剩 {free}',
  'dashboard.window.noWindow': '没有报告窗口大小，因此不显示比例。',
  'dashboard.window.recordedTrack': '此前记录的内容（估算）',
  'dashboard.window.uncoveredShort': '其余输入，未逐项记录',
  'dashboard.window.uncovered':
    '报告的输入中没有任何记录逐项列出的部分：这里包括这次运行没有测量的系统提示词和工具定义，以及存下时被截短的文字。这部分不标大小。',
  'dashboard.window.uncoveredMeasured':
    '报告的输入中没有任何记录逐项列出的部分：存下时被截短的文字、分叉时复制过来的运行，以及估算的误差。这部分不标大小。',
  'dashboard.window.estimate': '观测 {observed} 中，记录 {estimate}。',
  'dashboard.window.exceeds':
    '估算（{estimate}）超过了观测的 {observed}：估算只是粗略值，或者 CLI 实际发送的比存下的少。',
  'dashboard.window.noRecorded': '这次请求没有记录的构成。',
  'dashboard.window.nextLead': '下一次请求：',
  'dashboard.window.next':
    '如果对话继续，它会再次发送这些部分，再加上这次请求的回复和之后的内容，除非 agent 先压缩了对话。下一次请求本身没有记录。',
  'dashboard.window.nearFull':
    '报告的窗口已用 {pct}。如果对话继续，agent 可能在接近上限时压缩对话：用摘要替换较早的轮次，那些细节会离开上下文。',
  'dashboard.window.showLatest': '查看最近的请求',

  'dashboard.trend.title': '上下文趋势',
  'dashboard.trend.granularity': '按请求或按运行',
  'dashboard.trend.step': '按步',
  'dashboard.trend.turn': '按运行',
  'dashboard.trend.mode': '总量或变化',
  'dashboard.trend.total': '总量',
  'dashboard.trend.delta': '变化',
  'dashboard.trend.view': '面积或条目',
  'dashboard.trend.areas': '面积',
  'dashboard.trend.areasTip':
    '面积：每次请求带上的存储文字，按类别堆叠（估算值）。线是服务商报告的输入。',
  'dashboard.trend.deltaTip': '变化：每次请求的存储文字比前一次增加或减少了多少。',
  'dashboard.trend.dnaTip':
    'DNA：把每次请求画成它带上的存储条目，按顺序，每个条目一段。同一条目在各次请求间对齐，可以看出每次请求新加了什么。',
  'dashboard.trend.dnaDisabled':
    'DNA 只按步显示单次请求，每次最多 {max} 个：请关闭总览，并让显示范围不超过这个数量。',
  'dashboard.trend.extras': '叠加',
  'dashboard.trend.noOverlay': 'Token',
  'dashboard.trend.duration': '时长',
  'dashboard.trend.durationTip': '事件之间的步骤时间（虚线）。',
  'dashboard.trend.adaptive': '自适应',
  'dashboard.trend.adaptiveTip':
    '自适应刻度：让高度适应当前显示的请求，小的变化也看得见。关闭时，整个任务用同一个刻度。',
  'dashboard.trend.advanced': '高级',
  'dashboard.trend.advancedInUse': '高级（{count} 项已开启）',
  'dashboard.trend.overview': '总览',
  'dashboard.trend.overviewTip': '把整个任务铺满图表。关闭总览会恢复之前浏览的范围。',
  'dashboard.trend.aria': '{count} 列的上下文。用左右方向键选择。',
  'dashboard.trend.tipStep': '第 {index} 次请求 · 第 {turn} 次运行',
  'dashboard.trend.tipTurn': '第 {turn} 次运行 · {requests} 次请求',
  'dashboard.trend.observed': '观测',
  'dashboard.trend.noCategories': '这次请求没有记录的类别。',
  'dashboard.trend.stepTime': '步骤时间 {ms}（事件）',
  'dashboard.trend.noDuration': '没有记录时长。',
  'dashboard.trend.observedLegend': '观测输入（报告）',
  'dashboard.trend.durationLegend': '时长',
  'dashboard.trend.missing': '{count} 个没有类别（断开）',
  'dashboard.trend.dnaLoading': '正在读取条目…',
  'dashboard.trend.dnaNote': '条目大小为记录估算。',
  'dashboard.trend.window': '显示 {count} 个中的 {from}–{to}',
  'dashboard.trend.note':
    '面积：每次请求之前存下的文字，估算值。线：服务商报告的输入。单纯的升降不算事件。',

  'dashboard.browser.title': '上下文浏览器',
  'dashboard.browser.sources': '数据来源、未计入的内容和 CLI 自己的统计',
  'dashboard.browser.base': '与前一个比较',
  'dashboard.browser.previous': '上一次请求',
  'dashboard.browser.next': '下一次请求',
  'dashboard.browser.request': '第 {index} 次请求 · 第 {turn} 次运行',
  'dashboard.browser.bar': '构成（估算）',
  'dashboard.browser.platform':
    '其中 {tokens} 是平台在运行的提示词外加上的文字（附件、记忆、技能、SSH 服务器、沙箱提示、目标），按每次运行开始时这些文字的大小估算。这些文字本身不保存，所以这里没有对应条目。',
  'dashboard.browser.dna': '这次请求的条目（按顺序）',
  'dashboard.browser.dnaTip': '这次请求带上的每一项存储内容，按顺序排列（记录估算）。',
  'dashboard.browser.added': '与比较的请求相比新增 {count} 项',
  'dashboard.browser.new': '新增',
  'dashboard.browser.prefix.measuredTip':
    '按请求发出时的字符数估算，位于消息内容之前；原文不会保存。',
  'dashboard.browser.prefix.systemMeasured': '共 {chars} 个字符，分 {parts} 段，在请求发出时测量。',
  'dashboard.browser.prefix.systemMeasuredOne': '共 {chars} 个字符，只有一段，在请求发出时测量。',
  'dashboard.browser.prefix.systemNoText':
    '平台只记录系统提示词的大小，从不保存原文，因此这里无法显示原文。',
  'dashboard.browser.prefix.tools': '{count} 个工具',
  'dashboard.browser.prefix.toolList': '各工具定义的大小',
  'dashboard.browser.prefix.omitted': '另有 {count} 个较小的工具没有列出。',
  'dashboard.browser.prefix.others':
    '这次运行的请求还发出了另外 {count} 种前缀（子 agent、生成标题等），这里不显示。',
};
