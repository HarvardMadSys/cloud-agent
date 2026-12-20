// The Chinese for `./subscriptionSignIn.ts`. Only `./zh-CN.ts` imports it, so only
// readers of Chinese download it (see `../translate.ts`).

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
  'subscription.modeDescription': 'agent 用你自己在其厂商处的套餐运行，而不是模型连接。',
  'subscription.modeDescriptionNamed': 'agent 用你自己在其厂商处的套餐运行，而不是 {name}。',
  'subscription.modeSignInFirst':
    '在 agent 启动前，你需要先登录：发送后，任务会在“终端”标签页中打开该 agent 自带的登录命令，你一登录，消息就会运行。',
  'subscription.modeSignInFirstNamed':
    '在 {agent} 启动前，你需要先登录 {account}：发送后，任务会在“终端”标签页中打开 {agent} 自带的登录命令，你一登录，消息就会运行。',
  'subscription.modeSignInOnce':
    '在 {agent} 启动前，你需要先登录 {account}：发送后，任务会在“终端”标签页中打开 {agent} 自带的登录命令，你一登录，消息就会运行。之后的任务启动时即已登录。',
  'subscription.modeSignInEach':
    '在 {agent} 启动前，你需要先登录 {account}：发送后，任务会在“终端”标签页中打开 {agent} 自带的登录命令，你一登录，消息就会运行。每个任务都需要各自登录。',
  'subscription.modeSignedIn':
    '你在 {agent} 上的 {account} 登录已为你的任务保存，因此消息会立即运行。',
  'subscription.modeHint': '{description}{signIn}',
  'subscription.modeLeave': '改用模型连接',
  'subscription.modeLeaveNamed': '改用 {name}',
  'subscription.choice': '{model} · 你的 {account} 套餐',
  'subscription.choiceUnknown': '{model} · 你自己的订阅',
  'subscription.signIn': '登录 {account}',
  'subscription.signInHint':
    '此任务用你自己的 {account} 套餐运行 {agent}。请用 {agent} 自带的登录命令登录，它在这里以此任务的 agent 身份运行。登录只保存在此任务的沙箱里，本服务不会收到。沙箱运行期间登录一直有效；沙箱停止后，请在这里重新登录。',
  'subscription.signInHintKept':
    '此任务用你自己的 {account} 套餐运行 {agent}。请用 {agent} 自带的登录命令登录，它在这里以此任务的 agent 身份运行。本服务会加密保存该登录，供你的其他任务使用：登录一次，其他任务启动时也已登录。如需删除，请在“设置 → 模型”中忘记它。',
  'subscription.signInClaude':
    '打开它显示的链接，登录 Claude，然后把 Claude 给出的代码粘贴到终端中。',
  'subscription.signInCodex':
    '打开它显示的链接，并输入它显示的代码。如果 ChatGPT 拒绝，请先在 ChatGPT 的安全设置中允许设备代码登录。',
  'subscription.signInGrok': '打开它显示的链接，登录 Grok，然后输入它显示的代码。',
  'subscription.signInMuse': '打开它显示的链接，用你的 Meta 账号登录，然后批准它显示的代码。',
  'subscription.signInAntigravity':
    '打开它显示的链接，用你的 Google 账号登录，然后把 Google 给出的代码粘贴到终端中。',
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
    '你曾在某个任务中用 agent 自带的登录命令登录这些账号。本服务会加密保存这次登录，让你在该 agent 上的其他任务启动时即已登录。忘记某个登录即可将其删除：仍持有它的任务会在其 agent 下次启动时丢弃它，你需要在那里重新登录。',
  'subscription.keptItem': '{agent} · 你的 {account} 套餐',
  'subscription.keptForget': '忘记',
  'subscription.keptForgetLabel': '忘记你在 {agent} 上的 {account} 登录',
  'subscription.keptForgetFailed': '无法忘记该登录，请重试。',
  'subscription.keptNone': '现在没有为你的任务保存的登录。',
};
