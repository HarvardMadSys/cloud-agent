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
  'adminAccounts.mail.queuedOne': '已排队，将发给 1 个账号。',
  'adminAccounts.mail.queued': '已排队，将发给 {count} 个账号。',
  'adminAccounts.mail.cancelConfirmOne': '取消这封发给 1 个账号的邮件？它将不会被发送。',
  'adminAccounts.mail.cancelConfirm': '取消这封发给 {count} 个账号的邮件？它将不会被发送。',
  'adminAccounts.erase.rowsOne': '已擦除 1 行 Agent 数据。',
  'adminAccounts.erase.rows': '已擦除 {count} 行 Agent 数据。',
  'adminAccounts.policy.purgedOne': '已删除 1 条登录记录。',
  'adminAccounts.policy.purged': '已删除 {count} 条登录记录。',
  'adminAccounts.policy.purgeConfirmOne': '删除所有账号早于 1 天的登录记录？此操作无法撤销。',
  'archive.deleteBodyOne':
    '删除后你将无法再查看或恢复这个会话，正在运行的任务会被停止。此操作无法撤销。已 Fork 出的会话、已推送的分支和 PR 不受影响；与其他会话共用的工作区会保留。',
  'archive.deleteBody':
    '删除后你将无法再查看或恢复这些会话，正在运行的任务会被停止。此操作无法撤销。已 Fork 出的会话、已推送的分支和 PR 不受影响；与其他会话共用的工作区会保留。',
  'archive.deleteSkippedOne': '已排除 1 个正在准备 Fork 的会话。',
  'archive.deleteSkipped': '已排除 {count} 个正在准备 Fork 的会话。',
  'archive.andMoreOne': '另有 1 个会话',
  'archive.andMore': '另有 {count} 个会话',
};
