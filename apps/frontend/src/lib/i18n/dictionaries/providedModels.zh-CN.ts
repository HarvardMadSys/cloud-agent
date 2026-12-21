// The Chinese for `./providedModels.ts`. Only `./zh-CN.ts` imports it, so only
// readers of Chinese download it (see `../translate.ts`).

import type { providedModelsEn } from './providedModels';

export const providedModelsZhCN: Record<keyof typeof providedModelsEn, string> = {
  'provided.title': '可用模型',
  'adminModels.tab': '模型',
  'adminModels.section':
    '本部署向所有账号提供的模型、所有者在模型服务商处登录以获取自己的 key，以及所有者可接入的自有订阅。',
  'adminModels.title': '本部署提供的模型',
  'adminModels.description':
    '所有已准入的账号无需任何设置，就能用这些连接运行任务。添加连接只需填写名称、Base URL 和 API key：服务商为这个 key 列出的模型都会提供出去，所以要提供哪些模型、花费上限是多少，都请在服务商那边对这个 key 设置。key 只留在控制面，不会进入沙箱。没有使用记录的账号，默认使用最早启用的那个连接的第一个模型。',
  'adminModels.featureOff':
    '此部署已关闭模型连接功能。这里的内容不会提供给任何人；重新开启之前，无法添加、验证或启用连接。',
  'adminModels.noRelayHosts':
    '目前没有服务器可以运行本部署提供的模型。在有能连到模型中继的服务器加入之前，使用这些模型的运行会一直等待。',
  'adminModels.add': '添加提供的连接',
  'adminModels.empty': '还没有提供的连接。',
  'adminModels.search.label': '提供的模型',
  'adminModels.search.description': '本部署向所有账号提供的连接，以及它们的 key 列出的模型。',
  'adminModels.search.open': '打开「{section}」中的「{label}」',
  'adminModels.error.nameTaken': '已有同名的提供的连接。',
  'adminModels.error.modelTaken':
    '这把 key 列出了 {model}，而「{name}」已经提供了这个模型。一个模型只能由一个连接提供，请在服务商那边限定其中一把 key 的模型，让两边不重叠。',
  'adminModels.error.notFound': '此连接已不存在。请重新加载页面查看当前列表。',
  'adminModels.error.featureOff':
    '此部署已关闭模型连接功能。请先开启，再添加、验证或启用提供的连接。',
  'adminModels.error.generic': '请求失败，请重试。',
  'adminModels.invalid.name': '请输入名称，最多 64 个字符。',
  'adminModels.invalid.keyAgain': '请为新的 Base URL 重新填写 API key。',
  'adminModels.error.keyRequired':
    '要保存修改后的 Base URL，请重新填写 API key：已保存的 key 只会发送到保存它时的 Base URL。',
  'adminModels.form.addTitle': '新建提供的连接',
  'adminModels.form.editTitle': '编辑提供的连接',
  'adminModels.form.name': '名称',
  'adminModels.form.nameHint': '所有账号都会在模型选择器里看到这个名称。',
  'adminModels.form.keyHint':
    '只写：加密保存，之后不再显示，也不会发到沙箱。请使用专供此部署的 key：服务商为它列出的模型都会提供出去，这里也不限制账号的花费，所以请在服务商那边给这个 key 设好可用模型和预算。',
  'adminModels.form.keyAgainHint':
    'Base URL 已修改，请重新填写 API key：已保存的 key 只会发送到保存它时的 Base URL。',
  'adminModels.form.verifying':
    '正在读取服务商为这个 key 列出的模型，并逐个验证……最长可能需要四分钟，请不要关闭此页面。',
  'adminModels.form.createNote':
    '保存时会读取服务商为这个 key 列出的模型，并为每个模型发几个小请求进行验证，服务商可能对此计费。没有任何 Agent 能用的模型会保留下来，但不提供给任何人。连接保存后处于停用状态，请在它的卡片上启用。',
  'adminModels.form.verifyNote':
    '更换 key 或 Base URL 时，会重新读取服务商的模型，并逐个向服务商验证后才保存，服务商可能对这几个小请求计费。',
  'adminModels.accounts.account': '账号',
  'adminModels.accounts.model': '模型',
  'adminModels.usage.title': '用量',
  'adminModels.usage.description':
    '每个账号在每个 UTC 日、每个模型上的用量，数据来自服务商的应答。费用是每次应答报告的 token 数，按服务商当时给这个模型标的价格算出来的估计值，不是服务商的账单，也不用来限制使用。输入 token 包含缓存的部分。',
  'adminModels.usage.showSection': '按天显示用量',
  'adminModels.usage.hide': '收起用量',
  'adminModels.usage.from': '起始日（UTC）',
  'adminModels.usage.to': '结束日（UTC）',
  'adminModels.usage.show': '显示用量',
  'adminModels.usage.loading': '加载中…',
  'adminModels.usage.invalid': '起始日不能晚于结束日。',
  'adminModels.usage.empty': '这些天没有用量记录。',
  'adminModels.usage.day': '日期（UTC）',
  'adminModels.usage.requests': '请求次数',
  'adminModels.usage.inputTokens': '输入 token',
  'adminModels.usage.cachedTokens': '缓存 token',
  'adminModels.usage.outputTokens': '输出 token',
  'adminModels.usage.cost': '费用',
  'adminModels.usage.estimated': '其中 {count} 次按估算',
  'adminModels.usage.cacheWritten': '写入缓存 {count}',
  'adminModels.usage.estimatedNote':
    '按估算：服务商的应答没有给出用量，或在给出之前就中断了，所以这次请求按估算的输入和已经生成的输出记录。',
  'adminModels.usage.truncated': '匹配的行数超过了显示的数量。请缩短日期范围查看其余部分。',
  'adminModels.card.enableFeatureOff': '此部署已关闭模型连接功能，暂时无法启用。',
  'adminModels.card.keyRefused':
    '服务商自 {since} 起拒绝了已保存的 API key。在保存可用的 key 之前，此连接上的请求都会失败。',
  'adminModels.card.confirmDelete':
    '删除 {name}？所有账号在它上面运行的 Agent 进程都会停止，使用它的任务需要选择其他模型。此操作不会在服务商处撤销密钥。',
  'adminModels.card.delete': '删除 {name}',
  'adminModels.card.disable': '停用 {name}',
  'adminModels.card.confirmDisable':
    '停用 {name}？所有账号在它上面运行的 Agent 进程都会停止，重新启用之前无法在它上面开始新的运行。',
  'adminModels.error.listingFailed':
    '用这个 key 读不到服务商的模型列表。请检查 Base URL 和 key：服务商需要在 Base URL 下的 /models 列出模型。',
  'adminModels.error.listingEmpty': '服务商没有为这个 key 列出任何模型。',
  'adminModels.error.listingTooLong':
    '服务商为这个 key 列出的模型超过了一个连接能提供的数量。请在服务商那边把这个 key 限制为本部署要提供的模型。',
  'adminModels.card.modelsFromKey':
    '这些是服务商为这个 key 列出的模型。要增减模型，请在服务商那边修改 key，再回到这里重新读取。',
  'adminModels.card.refresh': '重新读取模型',
  'adminModels.card.refreshing': '正在读取服务商的模型，并验证新增的模型……',
  'adminModels.card.priceInOut': '每百万 token：输入 {input}，输出 {output}',
  'adminModels.card.priceCacheRead': '缓存读取 {amount}',
  'adminModels.card.priceCacheWrite': '缓存写入 {amount}',
  'adminModels.card.noListedPrice': '服务商未标价',
  'adminModels.card.unpricedNote':
    '服务商没有给 {models} 标价：这些模型的用量只记 token 数，不计费用。',
  'adminModels.error.noneUsable':
    '未保存：服务商为这个 key 列出的模型，没有一个能通过任何 Agent 的验证。',
  'adminModels.form.notVerified': '没有 Agent 能使用此模型。',
  'adminModels.card.notUsable': '没有 Agent 能使用此模型，所以不会提供给任何人。',
  'adminModels.notes.show': '为账号描述模型',
  'adminModels.notes.hide': '隐藏模型描述',
  'adminModels.notes.intro':
    '所有账号都会在“新建任务”的“模型”菜单里看到模型下方的描述，你推荐的模型旁会显示“推荐”。描述请控制在几个词内，最多 {max} 个字符，例如“快速”或“最强”。没有描述的模型只显示名称。',
  'adminModels.notes.description': '{model} 的描述',
  'adminModels.notes.placeholder': '几个词，例如“快速”',
  'adminModels.notes.recommended': '推荐',
  'adminModels.notes.recommendedLabel': '推荐 {model}',
  'adminModels.notes.save': '保存描述',
  'adminModels.notes.saved': '已保存。账号下次打开“新建任务”时即可看到。',
  'adminModels.error.noteUnknownModel':
    '你描述的某个模型已不在这个 key 的列表中。请重新加载页面后再试。',
};
