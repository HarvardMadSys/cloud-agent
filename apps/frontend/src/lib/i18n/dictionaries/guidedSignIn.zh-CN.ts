import type { guidedSignInEn } from './guidedSignIn';

export const guidedSignInZhCN: Record<keyof typeof guidedSignInEn, string> = {
  'subscription.signInHint':
    '此任务用你自己的 {account} 套餐运行 {agent}。登录只保存在此任务的沙箱里，沙箱停止后需要重新登录；本服务不会收到它。',
  'subscription.signInHintKept':
    '登录由隔离沙箱内的原版 {agent} CLI 完成，并加密保存供你的后续任务复用。可随时在“设置 → 模型”中删除。',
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
  'subscription.guidedDialogSubtitle':
    '在一次性隔离沙箱中通过原版 {agent} CLI 登录，完成后后续任务将自动连接你的 {account} 套餐。',
  'subscription.guidedStarting': '正在启动 {agent} 登录…',
  'subscription.guidedSaving': '正在加密保存你的 {account} 登录…',
  'subscription.guidedDone': '已登录 {account}',
  'subscription.guidedCodeLabel': '一次性验证码',
  'subscription.guidedCopy': '复制',
  'subscription.guidedCopied': '已复制',
  'subscription.guidedClose': '关闭',
  'subscription.guidedCancel': '取消',
  'subscription.guidedCopyAndOpen': '复制验证码并打开 {account} ↗',
  'subscription.guidedOpen': '打开 {account} 授权页 ↗',
  'subscription.guidedCodeCopied': '验证码已复制到剪贴板',
  'subscription.guidedCodexDeviceAuthNote':
    '如果 ChatGPT 拒绝设备码登录，请先在 ChatGPT 安全设置中开启 Device code sign-in。',
  'subscription.guidedWaiting': '正在等待 {account} 网页端确认授权…',
  'subscription.guidedStepOpen': '1. 打开 {account} 登录并复制页面给出的授权码',
  'subscription.guidedStepPaste': '2. 将 {account} 显示的授权码粘贴到下方',
  'subscription.guidedPastePlaceholder': '粘贴授权码…',
  'subscription.guidedSubmit': '确认连接',
  'subscription.guidedSubmitting': '正在发送…',
  'subscription.guidedShowTerminal': '查看原始终端输出',
  'subscription.guidedHideTerminal': '收起终端输出',
  'subscription.guidedStartFailed': '无法启动登录，请重试。',
  'subscription.guidedExitedError': '{agent} 登录未完成，请展开终端输出查看原因并重试。',
  'subscription.guidedReplaced':
    '你开始了另一次登录，因此这次登录已结束。请完成那一次，或在此重试。',
  'subscription.guidedBeingReplaced': '你开始了另一次登录，因此这次登录正在结束。请稍后重试。',
  'subscription.guidedSaveFailed': '无法保存你的 {account} 登录，请重试。',
};
