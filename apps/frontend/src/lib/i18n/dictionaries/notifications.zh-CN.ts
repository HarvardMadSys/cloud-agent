// The Chinese for `./notifications.ts`. Only `./zh-CN.ts` imports it, so only
// readers of Chinese download it (see `../translate.ts`).

import type { notificationsEn } from './notifications';

export const notificationsZhCN: Record<keyof typeof notificationsEn, string> = {
  'notifications.question': 'Agent 需要你的回答',
  'notifications.succeeded': 'Agent 已完成本轮任务',
  'notifications.failed': 'Agent 本轮任务失败',
  'notifications.cancelled': 'Agent 本轮任务已取消',
  'notifications.untitled': 'Agent 任务',
};
