import type { keptSignInsEn } from './keptSignIns';

export const keptSignInsZhCN: Record<keyof typeof keptSignInsEn, string> = {
  'subscription.keptTitle': '你的厂商订阅',
  'subscription.keptDescription':
    '已保存的登录会加密，用于之后的任务。按任务登录的账号仅在当次任务中有效。',
  'subscription.keptItem': '{agent} · 你的 {account} 套餐',
  'subscription.keptForget': '移除登录',
  'subscription.keptForgetLabel': '忘记你在 {agent} 上的 {account} 登录',
  'subscription.keptForgetFailed': '无法忘记该登录，请重试。',
  'subscription.keptNone': '现在没有为你的任务保存的登录。',
};
