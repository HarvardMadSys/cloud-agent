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
  'modelSource.personal': '{model} · {name}',
  'modelSource.personalUnknown': '{model} · 个人连接',
  'modelSource.providedUnknown': '{model} · 由本部署提供',
  'modelSource.unavailable': '{label}（不可用）',
  'modelSource.unavailableHint':
    '{label} 无法与 {runtime} 一起运行，或其连接已不再提供该模型。请选择模型后继续。',
  'modelSource.inheritedUnavailable': '此会话使用的 {label} 当前不可用，请为本轮选择模型。',
  'modelSource.usageExternal': '使用你自己的连接运行：费用由服务商计费，此处不统计其费用。',
  'modelSource.usageProvided': '使用本部署提供的模型运行，用的是本部署自己的 key。',
  'modelSource.steerQueued': '已选择其他模型，此消息将作为下一轮运行，不会加入正在运行的这一轮。',
  'modelSource.sendNowMismatch':
    '此消息使用的模型或来源与正在运行的这一轮不同，将作为单独的下一轮运行。',
};
