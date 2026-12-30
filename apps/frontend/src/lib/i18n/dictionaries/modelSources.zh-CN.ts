import type { modelSourcesEn } from './modelSources';

export const modelSourcesZhCN: Record<keyof typeof modelSourcesEn, string> = {
  'modelSource.setupTitle': '连接自己的模型后即可开始任务',
  'modelSource.setupDescription': '填写 FreeInference 或其他服务商的 Base URL、API key 和模型 ID。',
  'modelSource.setupDescriptionFirst': '你需要一个模型服务商的 API key。',
  'modelSource.setupDescriptionProvided': '本部署提供的 {name} 目前没有此账号可用的模型。',
  'modelSource.setupAction': '设置模型连接',
  'modelSource.connectionOffTitle': '启用模型连接后即可开始任务',
  'modelSource.connectionOffDescription': '你已有可以运行模型的连接，但它已停用。',
  'modelSource.connectionOffAction': '打开模型连接',
  'gettingStarted.enableModel': '启用模型连接',
  'modelSource.disabledTitle': '模型连接暂不可用',
  'modelSource.disabledDescription': '请联系此部署的运营方开启个人模型连接。',
  'modelSource.groupIncluded': '已包含 · {name}',
  'modelSource.groupOwn': '你的连接 · {name}',
  'modelSource.recommended': '推荐',
  'modelSource.context': '{size} 上下文',
  'modelSource.price': '每 1M token 输入 {input} / 输出 {output}',
  'modelSource.includedNote': '这些模型的费用由本部署承担。上下文大小和价格是服务商列出的数值。',
  'modelSource.personal': '{model} · {name}',
  'modelSource.personalUnknown': '{model} · 个人连接',
  'modelSource.providedUnknown': '{model} · 由本部署提供',
  'modelSource.unavailable': '{label}（不可用）',
  'modelSource.unavailableHint':
    '{label} 无法与 {runtime} 一起运行，或其连接已不再提供该模型。请选择模型后继续。',
  'modelSource.inheritedUnavailable': '此任务使用的 {label} 当前不可用，请为本次运行选择模型。',
  'modelSource.usageProvided': '使用本部署提供的模型运行。',
  'modelSource.steerQueued': '已选择其他模型，此消息将开始下一次运行，不会加入正在进行的这次运行。',
  'modelSource.sendNowMismatch':
    '此消息使用的模型或来源与正在进行的运行不同，将单独开始下一次运行。',
};
