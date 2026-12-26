// Chinese counts have one form; only "this" and "these" (这个 / 这些) differ.
// Admin-only account counts live in `countsAdmin.zh-CN.ts` so regular pages never download them.

import type { countsEn } from './counts';

type CoreCountKey = Exclude<keyof typeof countsEn, `adminAccounts.${string}`>;

export const countsZhCN: Record<CoreCountKey, string> = {
  'environment.variableCountOne': '1 个变量',
  'environment.variableCount': '{count} 个变量',
  'environment.confirmImportOne': '导入 1 个变量',
  'environment.confirmImport': '导入 {count} 个变量',
  'teams.memberCountOne': '1 名成员',
  'teams.memberCount': '{count} 名成员',
  'archive.deleteBody':
    '此操作无法撤销，正在进行的运行会被停止。已 Fork 出的任务、已推送的分支和 PR 会保留。',
  'archive.deleteUnpushed': '没有推送到 GitHub 的更改会被删除，除非有其他任务共用该工作区。',
  'archive.deleteSkippedOne': '已排除 1 个正在准备 Fork 的任务。',
  'archive.deleteSkipped': '已排除 {count} 个正在准备 Fork 的任务。',
  'archive.deleteScratchOne': '其中 1 个任务没有关联仓库，它的文件会随任务一起删除。',
  'archive.deleteScratch': '其中 {count} 个任务没有关联仓库，它们的文件会随任务一起删除。',
  'archive.andMoreOne': '另有 1 个任务',
  'archive.andMore': '另有 {count} 个任务',
  'dashboard.timing.executionsOne': '1 次执行',
  'dashboard.timing.executions': '{count} 次执行',
  'dashboard.timing.toolCallsOne': '1 次工具调用',
  'dashboard.timing.toolCalls': '{count} 次工具调用',
  'dashboard.timing.unpairedOne': '1 次调用没有结果，也就没有时长。',
  'goal.roundsRunOne': '已执行 1 轮',
  'files.filesCountOne': '1 个文件',
  'attach.mcpToolsOne': '1 个工具',
};
