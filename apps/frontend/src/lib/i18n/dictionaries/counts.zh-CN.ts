// The Chinese for `./counts.ts`. Chinese counts have one form, so the string
// for one reads like the string for any other number; only "this" and "these"
// (这个 / 这些) differ.

import type { countsEn } from './counts';

export const countsZhCN: Record<keyof typeof countsEn, string> = {
  'environment.variableCountOne': '1 个变量',
  'environment.variableCount': '{count} 个变量',
  'environment.confirmImportOne': '导入 1 个变量',
  'environment.confirmImport': '导入 {count} 个变量',
  'teams.memberCountOne': '1 名成员',
  'teams.memberCount': '{count} 名成员',
  'adminAccounts.totalOne': '共 1 个账号',
  'adminAccounts.total': '共 {count} 个账号',
  'adminAccounts.mail.recipientsOne': '1 个收件人（仅已验证地址）· {subject}',
  'adminAccounts.mail.recipients': '{count} 个收件人（仅已验证地址）· {subject}',
  'adminAccounts.mail.entryOne': '{status} · 1 个收件人 · {when}',
  'adminAccounts.mail.entry': '{status} · {count} 个收件人 · {when}',
  'adminAccounts.mail.confirmSendTextOne': '现在把这封邮件发给 1 个账号？',
  'adminAccounts.mail.confirmSendText': '现在把这封邮件发给 {count} 个账号？',
  'adminAccounts.mail.confirmScheduleTextOne': '在 {when} 把这封邮件发给 1 个账号？',
  'adminAccounts.mail.confirmScheduleText': '在 {when} 把这封邮件发给 {count} 个账号？',
  'adminAccounts.mail.sendToOne': '发送给 1 个账号',
  'adminAccounts.mail.sendTo': '发送给 {count} 个账号',
  'adminAccounts.mail.scheduleForOne': '定时发送给 1 个账号',
  'adminAccounts.mail.scheduleFor': '定时发送给 {count} 个账号',
  'adminAccounts.mail.queuedOne': '已排队，将发给 1 个账号。',
  'adminAccounts.mail.queued': '已排队，将发给 {count} 个账号。',
  'adminAccounts.mail.cancelConfirmOne': '取消这封发给 1 个账号的邮件？它将不会被发送。',
  'adminAccounts.mail.cancelConfirm': '取消这封发给 {count} 个账号的邮件？它将不会被发送。',
  'adminAccounts.erase.rowsOne': '已擦除 1 行 Agent 数据。',
  'adminAccounts.erase.rows': '已擦除 {count} 行 Agent 数据。',
  'adminAccounts.policy.purgedOne': '已删除 1 条登录记录。',
  'adminAccounts.policy.purged': '已删除 {count} 条登录记录。',
  'adminAccounts.policy.purgeConfirmOne': '删除所有账号早于 1 天的登录记录？此操作无法撤销。',
  'adminAccounts.policy.deleteOlderOne': '删除早于 1 天的记录',
  'adminAccounts.policy.deleteOlder': '删除早于 {days} 天的记录',
  'archive.deleteBodyOne':
    '删除后你将无法再查看或恢复这个任务，正在进行的运行会被停止。此操作无法撤销。已 Fork 出的任务、已推送的分支和 PR 不受影响；与其他任务共用的工作区会保留。',
  'archive.deleteBody':
    '删除后你将无法再查看或恢复这些任务，正在进行的运行会被停止。此操作无法撤销。已 Fork 出的任务、已推送的分支和 PR 不受影响；与其他任务共用的工作区会保留。',
  'archive.deleteSkippedOne': '已排除 1 个正在准备 Fork 的任务。',
  'archive.deleteSkipped': '已排除 {count} 个正在准备 Fork 的任务。',
  'archive.deleteScratchOne':
    '其中 1 个任务没有关联仓库，它的文件只保存在工作区，会随任务一起删除。',
  'archive.deleteScratch':
    '其中 {count} 个任务没有关联仓库，它们的文件只保存在工作区，会随任务一起删除。',
  'archive.andMoreOne': '另有 1 个任务',
  'archive.andMore': '另有 {count} 个任务',
  'dashboard.timing.executionsOne': '1 次执行',
  'dashboard.timing.executions': '{count} 次执行',
  'dashboard.timing.toolCallsOne': '1 次工具调用',
  'dashboard.timing.toolCalls': '{count} 次工具调用',
  'dashboard.timing.unpairedOne': '1 次调用没有结果，也就没有时长。',
  'adminAccounts.waitedOne': '1 天',
  'adminAccounts.sameNameOne': '另有 1 个账号也叫“{name}”：',
  'adminAccounts.erase.archivesOne': '1 个沙箱归档仍留在对象存储中，按其保留策略处理。',
  'adminAccounts.erase.teamsOne': '已删除它独自拥有的 1 个团队。',
  'adminAccounts.erase.environmentsOne': '它创建的 1 个团队环境保留在所属团队中。',
  'goal.roundsRunOne': '已执行 1 轮',
  'files.filesCountOne': '1 个文件',
  'attach.mcpToolsOne': '1 个工具',
};
