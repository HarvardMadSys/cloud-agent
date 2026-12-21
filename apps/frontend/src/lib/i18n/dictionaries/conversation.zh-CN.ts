// The Chinese for `./conversation.ts`. Only `./zh-CN.ts` imports it, so only
// readers of Chinese download it (see `../translate.ts`).

import type { conversationEn } from './conversation';

export const conversationZhCN: Record<keyof typeof conversationEn, string> = {
  'conversation.state.queued': '排队中',
  'conversation.state.running': '运行中',
  'conversation.state.idle': '空闲',
  'conversation.state.failed': '失败',
  'conversation.state.done': '已完成',
  'conversation.state.stopped': '已停止',
  'conversation.executionHistory': '执行记录（{count}）',
  'conversation.viewingExecution': '正在查看第 {number} 次执行',
  'conversation.executionHistoryHint': '选择一次历史执行，查看当时的活动记录。',
  'conversation.markdownImage': '图片：{alt}',
  'conversation.markdownImageUntitled': '图片',
};
