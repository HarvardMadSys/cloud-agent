// The Chinese for `./modelSelection.ts`. Only `./zh-CN.ts` imports it, so only
// readers of Chinese download it (see `../translate.ts`).

import { modelConnectionsZhCN } from './modelConnections.zh-CN';
import { modelSignInZhCN } from './modelSignIn.zh-CN';
import { modelSourcesZhCN } from './modelSources.zh-CN';
import { providedModelsZhCN } from './providedModels.zh-CN';

export const modelSelectionZhCN = {
  ...modelConnectionsZhCN,
  ...modelSignInZhCN,
  ...modelSourcesZhCN,
  ...providedModelsZhCN,
  'settings.model.title': '默认模型',
  'settings.model.description': '设置新任务使用的模型，创建任务时仍可更改。',
  'settings.model.label': '默认模型',
  'settings.model.choose': '选择模型',
  'settings.model.reset': '恢复默认',
  'settings.model.saving': '正在保存…',
  'settings.model.noneApplies':
    '新任务还没有默认模型。可以在这里选一个，也可以创建任务时在输入框里选。',
  'settings.model.retired': '{model}（已不可用）',
  'settings.model.effective': '新任务将使用 {model}。',
  'settings.model.noModels': '暂时没有可用模型。在有可用模型之前，新任务无法开始。',
  'settings.model.loading': '正在加载默认模型…',
  'settings.model.error': '无法加载默认模型。',
  'settings.model.saveError': '保存失败，之前的设置未改变。',
  'settings.model.retry': '重试',
  'composer.chooseModel': '先选择模型',
  'composer.chooseModelPlaceholder': '选择模型',
  'picker.search': '搜索…',
  'picker.noResults': '没有匹配的选项',
  'composer.model': '模型',
  'composer.reasoning': '推理强度',
  'composer.reasoningForTurn': '本轮推理强度',
  'effort.auto': '自动',
  'effort.autoOnly': '仅自动',
  'effort.unknown':
    '此模型的服务商没有声明支持哪些推理强度，因此按服务商默认值运行。服务商声明后，可在设置中刷新推理强度。',
  'effort.unsupported': '此模型的服务商没有声明此 Agent 可发送的推理强度，因此按服务商默认值运行。',
  'effort.dropped': '此模型不提供 {level}，推理强度已改回自动。',
} as const;
