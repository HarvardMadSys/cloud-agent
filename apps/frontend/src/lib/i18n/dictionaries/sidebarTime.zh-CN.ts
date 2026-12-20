// The Chinese for `./sidebarTime.ts`. Only `./zh-CN.ts` imports it, so only
// readers of Chinese download it (see `../translate.ts`).

import type { sidebarTimeEn } from './sidebarTime';

export const sidebarTimeZhCN: Record<keyof typeof sidebarTimeEn, string> = {
  'sidebar.justNow': '刚刚',
  'sidebar.minutesAgo': '{count}分钟',
  'sidebar.hoursAgo': '{count}小时',
  'sidebar.daysAgo': '{count}天',
  'sidebar.dateThisYear': '{month}/{day}',
  'sidebar.dateOtherYear': '{year}/{month}/{day}',
  'sidebar.statusAt': '{state} · {time}',
  'sidebar.agoJustNow': '刚刚',
  'sidebar.agoMinutes': '{count}分钟前',
  'sidebar.agoHours': '{count}小时前',
  'sidebar.agoDays': '{count}天前',
};
