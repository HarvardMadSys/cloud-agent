// The Chinese for `./sessionGate.ts`. Only `./zh-CN.ts` imports it, through
// `./accounts.zh-CN.ts`, so only readers of Chinese download it.

import type { sessionGateEn } from './sessionGate';

export const sessionGateZhCN: Record<keyof typeof sessionGateEn, string> = {
  'sessionGate.unavailableTitle': 'Agent 暂时不可用',
  'sessionGate.unavailable': '暂时无法确认你的访问权限，请稍后重试。',
  'sessionGate.tryAgain': '重试',
  'sessionGate.brokenTitle': 'Agent 不可用',
  'sessionGate.configuration': 'Agent 的登录配置有误。请联系服务管理员。',
  'sessionGate.invalidResponse': 'Agent 返回了无法识别的响应。请联系服务管理员。',
  'sessionGate.signInUnavailableTitle': '无法登录',
  'sessionGate.signInUnavailable': '此部署尚未配置登录。',
  'sessionGate.setup': '管理员设置',
};
