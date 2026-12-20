// The Chinese for `./modelSelection.ts`. Only `./zh-CN.ts` imports it, so only
// readers of Chinese download it (see `../translate.ts`).

import { modelConnectionsZhCN } from './modelConnections.zh-CN';
import { modelSignInZhCN } from './modelSignIn.zh-CN';
import { modelSourcesZhCN } from './modelSources.zh-CN';
import { providedModelsZhCN } from './providedModels.zh-CN';
import { subscriptionSignInZhCN } from './subscriptionSignIn.zh-CN';

export const modelSelectionZhCN = {
  ...modelConnectionsZhCN,
  ...modelSignInZhCN,
  ...modelSourcesZhCN,
  ...providedModelsZhCN,
  ...subscriptionSignInZhCN,
  'composer.chooseModel': '先选择模型',
  'composer.chooseModelPlaceholder': '选择模型',
  'picker.search': '搜索…',
  'picker.noResults': '没有匹配的选项',
  'composer.model': '模型',
  'composer.reasoning': '推理强度',
  'composer.runSettings': 'Agent、模型和推理强度',
  'composer.reasoningForTurn': '本次运行的推理强度',
  'composer.modelForTurn': '本次运行的模型',
  'effort.auto': '自动',
  'effort.autoOnly': '仅自动',
  'effort.unknown':
    '此模型的服务商没有声明支持哪些推理强度，因此按服务商默认值运行。服务商声明后，可在设置中刷新推理强度。',
  'effort.unknownProvided':
    '此模型的服务商没有声明支持哪些推理强度，因此按服务商默认值运行。此模型由本部署提供，服务商声明后，由本部署的管理员刷新推理强度。',
  'effort.unsupported': '此模型的服务商没有声明此 Agent 可发送的推理强度，因此按服务商默认值运行。',
  'effort.subscription': '用你自己的套餐时，此模型按自动运行：由 agent 自己选择推理强度。',
  'effort.dropped': '此模型不提供 {level}，推理强度已改回自动。',
  'effort.prefix': '推理强度：',
  'effort.level.none': '无',
  'effort.level.minimal': '极低',
  'effort.level.low': '低',
  'effort.level.medium': '中',
  'effort.level.high': '高',
  'effort.level.xhigh': '超高',
  'effort.level.max': '最高',
  'agent.about.antigravity': 'Google 的编程 Agent',
  'agent.about.claude-code': 'Anthropic 的编程 Agent',
  'agent.about.codex': 'OpenAI 的编程 Agent',
  'agent.about.grok': 'xAI 的编程 Agent',
  'agent.about.kilo': '开源编程 Agent',
  'agent.about.muse': 'Meta 的编程 Agent',
  'agent.about.opencode': '开源编程 Agent',
  'agent.about.pi': '开源编程 Agent',
} as const;
