import type { keptSignInsEn } from './keptSignIns';

export const keptSignInsZhCN: Record<keyof typeof keptSignInsEn, string> = {
  'subscription.signInAgain': '重新登录',
  'subscription.keptTitle': '你的厂商订阅',
  'subscription.keptDescription':
    '使用官方原版 CLI 以你自己的厂商订阅运行对应 Agent。跨任务保存的登录会加密存储并可随时忘记；按任务登录的渠道凭证仅驻留单任务沙箱内存。',
  'subscription.keptItem': '{agent} · 你的 {account} 套餐',
  'subscription.keptPerTaskNote': '凭证仅保存在单任务沙箱内存中，本服务绝不存储。',
  'subscription.keptNotSignedInNote': '提前登录一次，之后新建 {agent} 任务即可直接运行。',
  'subscription.keptSignedInNote': '已加密保存，新建 {agent} 任务启动时自动复用。',
  'subscription.keptForget': '忘记',
  'subscription.keptForgetLabel': '忘记你在 {agent} 上的 {account} 登录',
  'subscription.keptForgetFailed': '无法忘记该登录，请重试。',
  'subscription.keptNone': '现在没有为你的任务保存的登录。',
};
