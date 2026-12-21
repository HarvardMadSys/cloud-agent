// The Chinese for `./modelSources.ts`. Only `./zh-CN.ts` imports it, so only
// readers of Chinese download it (see `../translate.ts`).

import type { modelSourcesEn } from './modelSources';

export const modelSourcesZhCN: Record<keyof typeof modelSourcesEn, string> = {
  'modelSource.setupTitle': '连接自己的模型后即可开始任务',
  'modelSource.setupDescription':
    '填写 FreeInference 或其他服务商的 Base URL、API key 和模型 ID。费用和使用额度由服务商管理，此账号不提供共享模型额度。',
  'modelSource.setupDescriptionProvided':
    '本部署提供的 {name} 目前没有此账号可用的模型。要开始任务，请添加自己的连接：填写服务商的 Base URL、API key 和模型 ID，费用和使用额度由服务商管理。',
  'modelSource.setupAction': '设置模型连接',
  'modelSource.connectionOffTitle': '启用模型连接后即可开始任务',
  'modelSource.connectionOffDescription':
    '你已有可以运行模型的连接，但它已停用。请在模型连接中启用它，无需重新设置。',
  'modelSource.connectionOffAction': '打开模型连接',
  'gettingStarted.enableModel': '启用模型连接',
  'modelSource.disabledTitle': '模型连接暂不可用',
  'modelSource.disabledDescription':
    '运营方已关闭此部署的个人模型连接功能。请联系运营方开启后再开始任务。',
  'modelSource.groupIncluded': '已包含 · {name}',
  'modelSource.groupOwn': '你的连接 · {name}',
  'modelSource.recommended': '推荐',
  'modelSource.context': '{size} 上下文',
  'modelSource.price': '每 1M token 输入 {input} / 输出 {output}',
  'modelSource.factsNote':
    '“已包含”的模型，其上下文大小和价格是服务商列出的数值，费用由本部署承担。Agent 在这些模型上使用的窗口可能更小：Claude Code 最多使用 200k。',
  'modelSource.personal': '{model} · {name}',
  'modelSource.personalUnknown': '{model} · 个人连接',
  'modelSource.providedUnknown': '{model} · 由本部署提供',
  'modelSource.unavailable': '{label}（不可用）',
  'modelSource.unavailableHint':
    '{label} 无法与 {runtime} 一起运行，或其连接已不再提供该模型。请选择模型后继续。',
  'modelSource.inheritedUnavailable': '此任务使用的 {label} 当前不可用，请为本次运行选择模型。',
  'modelSource.usageProvided': '使用本部署提供的模型运行，用的是本部署自己的 key。',
  'modelSource.steerQueued': '已选择其他模型，此消息将开始下一次运行，不会加入正在进行的这次运行。',
  'modelSource.sendNowMismatch':
    '此消息使用的模型或来源与正在进行的运行不同，将单独开始下一次运行。',
};
