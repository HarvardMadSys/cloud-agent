// The Chinese for `./subscriptionSignIn.ts`. Only `./zh-CN.ts` imports it, so only
// readers of Chinese download it (see `../translate.ts`).

import type { subscriptionSignInEn } from './subscriptionSignIn';

export const subscriptionSignInZhCN: Record<keyof typeof subscriptionSignInEn, string> = {
  'subscription.modeOffer': '自己有某个 agent 厂商的套餐？',
  'subscription.modeUse': '用你自己的订阅运行',
  'subscription.modeTitle': '你自己的订阅',
  'subscription.modeDescription':
    'agent 用你自己在其厂商处的套餐运行，而不是模型连接。对话开始后，请在它的“终端”标签页中用该 agent 自带的登录命令登录。对话的沙箱运行期间，登录一直有效。',
  'subscription.modeLeave': '改用模型连接',
  'subscription.choice': '{model} · 你的 {account} 套餐',
  'subscription.choiceUnknown': '{model} · 你自己的订阅',
  'subscription.signIn': '登录 {account}',
  'subscription.signInHint':
    '此对话用你自己的 {account} 套餐运行 {agent}。请用 {agent} 自带的登录命令登录，它在这里以此对话的 agent 身份运行。登录只保存在此对话的沙箱里，本服务不会收到。沙箱运行期间登录一直有效；沙箱停止后，请在这里重新登录。',
  'subscription.signInClaude':
    '打开它显示的链接，登录 Claude，然后把 Claude 给出的代码粘贴到终端中。',
  'subscription.signInCodex':
    '打开它显示的链接，并输入它显示的代码。如果 ChatGPT 拒绝，请先在 ChatGPT 的安全设置中允许设备代码登录。',
  'subscription.signInGrok': '打开它显示的链接，登录 Grok，然后输入它显示的代码。',
  'subscription.signInMuse': '打开它显示的链接，用你的 Meta 账号登录，然后批准它显示的代码。',
  'subscription.signInAntigravity':
    '打开它显示的链接，用你的 Google 账号登录，然后把 Google 给出的代码粘贴到终端中。',
};
