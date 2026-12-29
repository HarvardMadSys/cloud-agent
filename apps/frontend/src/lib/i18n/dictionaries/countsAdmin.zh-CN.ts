import type { countsEn } from './counts';

type AdminCountKey = Extract<keyof typeof countsEn, `adminAccounts.${string}`>;

export const countsAdminZhCN: Record<AdminCountKey, string> = {
  'adminAccounts.totalOne': '共 1 个账号',
  'adminAccounts.total': '共 {count} 个账号',
  'adminAccounts.membersOfOne': '{team} 的 1 名成员',
  'adminAccounts.membersOf': '{team} 的 {count} 名成员',
  'adminAccounts.mail.peopleOne': '1 人',
  'adminAccounts.mail.peopleCount': '{count} 人',
  'adminAccounts.mail.sendToOne': '发送给 1 人',
  'adminAccounts.mail.sendTo': '发送给 {count} 人',
  'adminAccounts.mail.scheduleForOne': '定时发送给 1 人',
  'adminAccounts.mail.scheduleFor': '定时发送给 {count} 人',
  'adminAccounts.mail.confirmSendTextOne': '现在把这封邮件发给 1 人？',
  'adminAccounts.mail.confirmSendText': '现在把这封邮件发给 {count} 人？',
  'adminAccounts.mail.confirmScheduleTextOne': '在 {when} 把这封邮件发给 1 人？',
  'adminAccounts.mail.confirmScheduleText': '在 {when} 把这封邮件发给 {count} 人？',
  'adminAccounts.mail.queuedOne': '正在发送给 1 人',
  'adminAccounts.mail.queued': '正在发送给 {count} 人',
  'adminAccounts.mail.scheduledOne': '已安排发送给 1 人',
  'adminAccounts.mail.scheduled': '已安排发送给 {count} 人',
  'adminAccounts.mail.cancelTextOne': '1 人将不会收到它。',
  'adminAccounts.mail.cancelText': '{count} 人将不会收到它。',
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
