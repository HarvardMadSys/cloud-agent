// The Chinese for `./turnNavigation.ts`. Only `./zh-CN.ts` imports it, so only
// readers of Chinese download it (see `../translate.ts`).

import type { turnNavigationEn } from './turnNavigation';

export const turnNavigationZhCN: Record<keyof typeof turnNavigationEn, string> = {
  'turnNavigation.rail': '此任务的运行',
  'turnNavigation.emptyPreview': '暂无消息文本',
  'turnNavigation.turn': '第 {turn} 次运行',
  'turnNavigation.attempt': '第 {attempt} 次尝试',
  'turnNavigation.jump': '跳转到第 {turn} 次运行',
  'turnNavigation.backToBottom': '回到底部',
  'turnNavigation.newContent': '下方有新内容',
  'turnNavigation.unavailable': '该次运行暂不可定位。',
  'turnNavigation.state.queued': '排队中',
  'turnNavigation.state.running': '运行中',
  'turnNavigation.state.needsReview': '已完成',
  'turnNavigation.state.done': '已完成',
  'turnNavigation.state.failed': '失败',
  'turnNavigation.state.cancelled': '已停止',
};
