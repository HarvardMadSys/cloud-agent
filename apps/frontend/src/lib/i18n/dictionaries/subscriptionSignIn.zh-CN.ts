import type { subscriptionSignInEn } from './subscriptionSignIn';

export const subscriptionSignInZhCN: Record<keyof typeof subscriptionSignInEn, string> = {
  'subscription.plan': '你的 {account} 套餐',
  'subscription.own': '你自己的套餐',
  'subscription.planOnly': '只能用你自己的 {account} 套餐运行',
  'subscription.signInToUse': '登录后可用',
  'subscription.signedIn': '已登录',
  'subscription.planKept': '已登录：你的任务启动时会使用之前某个任务中保存的登录。',
  'subscription.planOnce':
    '登录后可用：在 {agent} 启动前，你需要先在任务的“终端”标签页中登录。之后的任务启动时即已登录。',
  'subscription.planEach':
    '登录后可用：在 {agent} 启动前，你需要先在任务的“终端”标签页中登录。每个任务都需要各自登录。',
  'subscription.planUnknown':
    '如果 {agent} 尚未登录，你需要在它启动前先在任务的“终端”标签页中登录。',
  'subscription.modeSignInFirst': '发送后，请在任务的“终端”标签页中登录。',
  'subscription.modeSignInFirstNamed': '发送后，请在任务的“终端”标签页中登录 {account}。',
  'subscription.modeSignInOnce': '之后的 {agent} 任务启动时即已登录。',
  'subscription.modeSignInEach': '每个 {agent} 任务都需要各自登录。',
  'subscription.modeSignedIn': '已登录 {account}',
  'subscription.modeLeave': '改用模型连接',
  'subscription.modeLeaveNamed': '改用 {name}',
  'subscription.choice': '{model} · 你的 {account} 套餐',
  'subscription.choiceUnknown': '{model} · 你自己的订阅',
  'subscription.signIn': '登录 {account}',
  'subscription.signInHint':
    '此任务用你自己的 {account} 套餐运行 {agent}。登录只保存在此任务的沙箱里，沙箱停止后需要重新登录；本服务不会收到它。',
  'subscription.signInHintKept':
    '此任务用你自己的 {account} 套餐运行 {agent}。可在“设置 → 模型”中删除保存的登录。',
  'subscription.signInKept': '登录会加密保存，供你的其他任务使用。',
  'subscription.signInOther': '请按终端显示的步骤登录。',
  'subscription.signInClaude':
    '打开终端显示的链接，登录 Claude，然后把 Claude 给出的代码粘贴到终端中。',
  'subscription.signInCodex':
    '打开终端显示的链接，并输入其中的代码。如果 ChatGPT 拒绝，请先在 ChatGPT 的安全设置中允许设备代码登录。',
  'subscription.signInGrok': '打开终端显示的链接，登录 Grok，然后输入终端中的代码。',
  'subscription.signInMuse': '打开终端显示的链接，用你的 Meta 账号登录，然后批准其中的代码。',
  'subscription.signInAntigravity':
    '打开终端显示的链接，用你的 Google 账号登录，然后把 Google 给出的代码粘贴到终端中。',
  'conversation.state.signIn': '等待登录',
  'subscription.startTitle': '登录 {account} 以启动 {agent}',
  'subscription.startRuns': '请在“终端”标签页中完成登录：你一登录，消息就会运行。',
  'subscription.failedTitle': '{agent} 尚未在此任务中登录 {account}',
  'subscription.failedResends': '登录后，你的消息会自动重新发送。',
  'subscription.failedSendAgain': '请登录，然后重新发送你的消息。',
  'subscription.failedSendAgainFiles': '请登录，然后重新发送你的消息，并重新附上它的文件。',
  'subscription.resendChanged': '你已登录。任务在这条消息失败后已有新进展，因此它没有重新发送。',
  'subscription.resendFailed': '你已登录，但你的消息无法重新发送。请重新发送。',
  'subscription.keptTitle': '为你的任务保存的登录',
  'subscription.keptDescription':
    '你在任务中的登录会加密保存，让其他任务启动时即已登录。忘记后会将其删除，仍持有它的任务会在 agent 下次启动时丢弃它。',
  'subscription.keptItem': '{agent} · 你的 {account} 套餐',
  'subscription.keptForget': '忘记',
  'subscription.keptForgetLabel': '忘记你在 {agent} 上的 {account} 登录',
  'subscription.keptForgetFailed': '无法忘记该登录，请重试。',
  'subscription.keptNone': '现在没有为你的任务保存的登录。',
};
