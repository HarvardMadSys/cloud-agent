import type { countsEn } from './counts';

type AdminCountKey = Extract<keyof typeof countsEn, `adminAccounts.${string}`>;

export const countsAdminZhCN: Record<AdminCountKey, string> = {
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
  'adminAccounts.waitedOne': '1 天',
  'adminAccounts.sameNameOne': '另有 1 个账号也叫“{name}”：',
  'adminAccounts.erase.archivesOne': '1 个沙箱归档仍留在对象存储中，按其保留策略处理。',
  'adminAccounts.erase.snapshotsOne': '1 个环境快照仍留在对象存储中，按其保留策略处理。',
  'adminAccounts.erase.teamsOne': '已删除它独自拥有的 1 个团队。',
  'adminAccounts.erase.environmentsOne': '它创建的 1 个团队环境保留在所属团队中。',
  'adminAccounts.teams.ineligibleOne':
    '另有 1 名成员不能接管该团队：其账号已关闭、已停用或未获批准。',
  'adminAccounts.teams.ineligible':
    '另有 {count} 名成员不能接管该团队：其账号已关闭、已停用或未获批准。',
};
