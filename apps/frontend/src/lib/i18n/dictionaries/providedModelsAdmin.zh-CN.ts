import type { providedModelsEn } from './providedModels';

type AdminProvidedModelsKey = Extract<keyof typeof providedModelsEn, `adminModels.${string}`>;

export const providedModelsAdminZhCN: Record<AdminProvidedModelsKey, string> = {
  'adminModels.settings': '设置',
  'adminModels.close': '关闭',
  'adminModels.description':
    '有使用权限的账号不需要自己的 key，就能用这些连接运行任务。新账号默认使用最早添加且已开启的连接的第一个模型。服务商为 key 列出的模型都会提供出去，这里也不限制账号的花费，所以请在服务商那边给 key 设好可用模型和预算。',
  'adminModels.featureOff':
    '此部署已关闭模型连接功能，所以这里的内容不会提供给任何人，也无法添加或开启连接。',
  'adminModels.noRelayHosts':
    '目前没有服务器可以运行本部署提供的模型：在能连到模型中继的服务器加入之前，使用这些模型的任务会一直等待。',
  'adminModels.add': '添加连接',
  'adminModels.empty': '还没有模型连接。',
  'adminModels.search.label': '提供的模型',
  'adminModels.search.description': '本部署向所有账号提供的连接，以及它们的 key 列出的模型。',
  'adminModels.search.open': '打开「{section}」中的「{label}」',
  'adminModels.error.nameTaken': '已有同名的连接。',
  'adminModels.error.modelTaken':
    '这把 key 列出了 {model}，而「{name}」已经提供了这个模型。一个模型只能由一个连接提供，请在服务商那边限定其中一把 key 的模型，让两边不重叠。',
  'adminModels.error.notFound': '此连接已不存在。请重新加载页面查看当前列表。',
  'adminModels.error.featureOff':
    '此部署已关闭模型连接功能。请先打开此功能，再添加、验证或开启连接。',
  'adminModels.error.generic': '请求失败，请重试。',
  'adminModels.invalid.name': '请输入名称，最多 64 个字符。',
  'adminModels.invalid.keyAgain': '请为新的 Base URL 重新填写 API key。',
  'adminModels.error.keyRequired':
    '要保存修改后的 Base URL，请重新填写 API key：已保存的 key 只会发送到保存它时的 Base URL。',
  'adminModels.form.addTitle': '添加模型连接',
  'adminModels.form.add': '检查并添加',
  'adminModels.form.edit': '编辑 {name}',
  'adminModels.form.name': '名称',
  'adminModels.form.nameHint': '所有账号都会在模型选择器里看到这个名称。',
  'adminModels.form.keyHint':
    '请使用专供此部署的 key。它会加密保存，之后不再显示，也不会发到沙箱。',
  'adminModels.form.verifying': '正在读取模型并逐个检查，最长可能需要四分钟。请不要关闭此页面。',
  'adminModels.form.createNote':
    '每个模型都会用几个小请求检查，服务商可能对此计费。连接添加后处于关闭状态。',
  'adminModels.form.verifyNote': '会重新用几个小请求检查每个模型，服务商可能对此计费。',
  'adminModels.accounts.account': '账号',
  'adminModels.accounts.model': '模型',
  'adminModels.table.label': '{name} 的模型',
  'adminModels.table.price': '每百万 token 价格，输入 / 输出',
  'adminModels.table.agents': 'Agent',
  'adminModels.usage.title': '按天查看用量',
  'adminModels.usage.of': '{name} 按天的用量',
  'adminModels.usage.table': '按日期、账号和模型统计的用量',
  'adminModels.usage.description':
    '每个账号在每个模型、每个 UTC 日的用量，数据来自服务商的应答。费用按服务商当时标的价格估算，不是服务商的账单；没有标价的模型不计费用。输入 token 包含缓存的部分。标为按估算的请求，是服务商的应答没有给出用量。',
  'adminModels.usage.from': '起始日（UTC）',
  'adminModels.usage.to': '结束日（UTC）',
  'adminModels.usage.show': '显示用量',
  'adminModels.usage.loading': '加载中…',
  'adminModels.usage.invalid': '起始日不能晚于结束日。',
  'adminModels.usage.empty': '这些天没有用量记录。',
  'adminModels.usage.day': '日期（UTC）',
  'adminModels.usage.requests': '请求次数',
  'adminModels.usage.tokens': 'Token',
  'adminModels.usage.inputTokens': '输入 token',
  'adminModels.usage.cachedTokens': '缓存 token',
  'adminModels.usage.outputTokens': '输出 token',
  'adminModels.usage.cost': '费用',
  'adminModels.usage.estimatedCost': '估算费用',
  'adminModels.usage.leavesOut': '费用不包括没有标价的模型。',
  'adminModels.usage.costByDay': '每天的估算费用',
  'adminModels.usage.estimated': '其中 {count} 次按估算',
  'adminModels.usage.cacheWritten': '写入缓存 {count}',
  'adminModels.usage.truncated': '匹配的行数超过了显示的数量。请缩短日期范围查看其余部分。',
  'adminModels.card.enableFeatureOff': '此部署已关闭模型连接功能，暂时无法开启。',
  'adminModels.card.keyRefused':
    '服务商自 {since} 起拒绝了已保存的 API key。在保存可用的 key 之前，此连接上的请求都会失败。',
  'adminModels.card.on': '已开启',
  'adminModels.card.off': '已关闭',
  'adminModels.card.turnOn': '开启',
  'adminModels.card.turnOff': '关闭',
  'adminModels.card.actions': '{name} 的操作',
  'adminModels.card.weekCost': '最近 7 天的估算费用：{cost}',
  'adminModels.card.weekCostMore': '最近 7 天的估算费用：超过 {cost}',
  'adminModels.card.weekPricedOnly': '{text}，只包括有标价的模型',
  'adminModels.card.weekRequests': '最近 7 天的请求次数：{count}',
  'adminModels.card.weekRequestsMore': '最近 7 天的请求次数：超过 {count}',
  'adminModels.card.weekUnread': '无法读取最近 7 天的用量',
  'adminModels.card.deleteTitle': '删除 {name}？',
  'adminModels.card.deleteText':
    '所有账号在它上面运行的 Agent 进程都会停止，使用它的任务需要选择其他模型。此操作不会在服务商处撤销密钥。',
  'adminModels.card.offTitle': '关闭 {name}？',
  'adminModels.card.offText':
    '所有账号在它上面运行的 Agent 进程都会停止，重新开启之前无法在它上面开始新的轮次。',
  'adminModels.error.listingFailed':
    '用这个 key 读不到服务商的模型列表。请检查 Base URL 和 key：服务商需要在 Base URL 下的 /models 列出模型。',
  'adminModels.error.listingEmpty': '服务商没有为这个 key 列出任何模型。',
  'adminModels.error.listingTooLong':
    '服务商为这个 key 列出的模型超过了一个连接能提供的数量。请在服务商那边把这个 key 限制为本部署要提供的模型。',
  'adminModels.card.refresh': '重新读取模型',
  'adminModels.card.refreshing': '正在读取模型…',
  'adminModels.card.priceInOut': '每百万 token：输入 {input}，输出 {output}',
  'adminModels.card.priceCacheRead': '缓存读取 {amount}',
  'adminModels.card.priceCacheWrite': '缓存写入 {amount}',
  'adminModels.card.noListedPrice': '服务商未标价',
  'adminModels.error.noneUsable':
    '未保存：服务商为这个 key 列出的模型，没有一个能通过任何 Agent 的验证。',
  'adminModels.form.notVerified': '没有 Agent 能使用此模型。',
  'adminModels.card.notUsable': '没有 Agent 能使用此模型，所以不会提供给任何人。',
  'adminModels.notes.intro':
    '用户会在“新建任务”的“模型”菜单里，看到模型名称下方的说明，以及你推荐的模型旁的“推荐”。',
  'adminModels.notes.title': '给用户的说明',
  'adminModels.notes.shown': '给用户的说明：{description}',
  'adminModels.notes.description': '{model} 的说明',
  'adminModels.notes.placeholder': '几个词，例如“快速”',
  'adminModels.notes.recommended': '推荐',
  'adminModels.notes.recommendedLabel': '推荐 {model}',
  'adminModels.notes.saved': '已保存。用户下次打开“新建任务”时即可看到。',
  'adminModels.error.noteUnknownModel':
    '有说明的某个模型已不在这个 key 的列表中。请重新加载页面后再试。',
};
