// The Chinese for `./notifications.ts`. Only `./zh-CN.ts` imports it, so only
// readers of Chinese download it (see `../translate.ts`).

import type { notificationsEn } from './notifications';

export const notificationsZhCN: Record<keyof typeof notificationsEn, string> = {
  'notifications.question': 'Agent 需要你的回答',
  'notifications.succeeded': '运行已完成',
  'notifications.failed': '运行失败',
  'notifications.cancelled': '运行已取消',
  'notifications.untitled': '未命名任务',
};
