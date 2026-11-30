// The Chinese for `./composer.ts`. Only `./zh-CN.ts` imports it, so only
// readers of Chinese download it (see `../translate.ts`).

import type { composerEn } from './composer';

export const composerZhCN: Record<keyof typeof composerEn, string> = {
  'composer.send': '发送',
  'composer.sendHint': '发送 — 回车发送，Shift+回车换行',
  'composer.queue': '排队',
  'composer.queueHint': '当前轮次结束后发送',
  'composer.steer': '立即引导',
  'composer.steerHint': '发送到当前轮次 — {keys}',
  'composer.options': '提示词选项',
  'composer.todos': '待办',
  'composer.todosInProgress': '{count} 项进行中',
  'composer.todosPending': '{count} 项待处理',
  'composer.todosCompleted': '{count} 项已完成',
  'composer.todosCount': '共 {count} 项',
};
