import type { subscriptionSignInEn } from './subscriptionSignIn';

export const subscriptionSignInZhCN: Record<keyof typeof subscriptionSignInEn, string> = {
  'subscription.plan': '你的 {account} 套餐',
  'subscription.own': '你自己的套餐',
  'subscription.planOnly': '只能用你自己的 {account} 套餐运行',
  'subscription.signInAction': '登录',
  'subscription.perTaskSignIn': '按任务登录',
  'subscription.signedIn': '已登录',
  'subscription.planKept': '已登录：你的任务启动时会使用之前保存的登录。',
  'subscription.planOnce':
    '可在此直接登录一次，或在任务的“终端”标签页中登录。之后的任务启动时即已登录。',
  'subscription.planEach':
    '按任务登录：为遵循厂商条款，凭证仅保存在单任务沙箱内存中；发送任务后一步完成授权。',
  'subscription.planUnknown':
    '如果 {agent} 尚未登录，你需要在它启动前先在任务的“终端”标签页中登录。',
  'subscription.modeSignInFirst': '发送后，请在任务的“终端”标签页中登录。',
  'subscription.modeSignInFirstNamed': '发送后，请在任务的“终端”标签页中登录 {account}。',
  'subscription.modeSignInOrAfterNamed': '或在发送后于任务的“终端”标签页中登录。',
  'subscription.modeSignInOnce': '登录一次后，之后的 {agent} 任务启动时即已登录。',
  'subscription.modeSignInEach': '每个 {agent} 任务各自独立登录，凭证绝不离开任务沙箱。',
  'subscription.modeSignedIn': '已登录 {account}',
  'subscription.modeLeave': '改用模型连接',
  'subscription.modeLeaveNamed': '改用 {name}',
  'subscription.choice': '{model} · 你的 {account} 套餐',
  'subscription.choiceUnknown': '{model} · 你自己的订阅',
  'subscription.signIn': '登录 {account}',
  'conversation.state.signIn': '等待登录',
  'subscription.startTitle': '登录 {account} 以启动 {agent}',
  'subscription.startRuns': '请在“终端”标签页中完成登录：你一登录，消息就会运行。',
  'subscription.failedTitle': '{agent} 尚未在此任务中登录 {account}',
  'subscription.failedResends': '登录后，你的消息会自动重新发送。',
  'subscription.failedSendAgain': '请登录，然后重新发送你的消息。',
  'subscription.failedSendAgainFiles': '请登录，然后重新发送你的消息，并重新附上它的文件。',
  'subscription.resendChanged': '你已登录。任务在这条消息失败后已有新进展，因此它没有重新发送。',
  'subscription.resendFailed': '你已登录，但你的消息无法重新发送。请重新发送。',
};
