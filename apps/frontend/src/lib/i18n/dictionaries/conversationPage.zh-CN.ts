// The Chinese for `./conversationPage.ts`. Only `./zh-CN.ts` imports it,
// through `./conversationActivity.zh-CN.ts`, so only readers of Chinese
// download it.

import type { conversationPageEn } from './conversationPage';

export const conversationPageZhCN: Record<keyof typeof conversationPageEn, string> = {
  'conversationPage.progress': '任务进度',
  'conversationPage.activity': 'Agent 活动',
  'conversationPage.usage': '用量',
  'conversationPage.runUsage': '本次运行用量',
  'conversationPage.modelCalls.one': '{count} 次模型调用',
  'conversationPage.modelCalls.other': '{count} 次模型调用',
  'conversationPage.inputTokens': '输入 {count} Token',
  'conversationPage.outputTokens': '输出 {count} Token',
  'conversationPage.usageUnavailable': 'Token 总数不可用。',
  'conversationPage.reportedByAgent': '由 Agent 上报。',
  'conversationPage.reportedByAgentTitle':
    '只统计 Agent 能归到这次运行的模型调用；这次运行结束后仍在继续的 Codex 子智能体工作不计入。',
  'conversationPage.forked': '任务已 Fork',
  'conversationPage.forkFailed': '无法 Fork 这个任务',
  'conversationPage.forkSharedConfirm':
    '这会创建另一个共用同一工作区的任务。同时编辑可能互相冲突或覆盖。要继续吗？',
  'conversationPage.stopFailed': '无法停止这次运行',
  'conversationPage.loadingTerminal': '正在加载终端…',
  'conversationPage.loadingFiles': '正在加载文件…',
  'conversationPage.loadingTrajectory': '正在加载轨迹…',
  'conversationPage.loadingDetails': '正在加载详情…',
  'conversationPage.loadingChanges': '正在加载改动…',
  'conversationPage.loadingSideChat': '正在加载侧聊…',
};
