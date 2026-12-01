// The Chinese for `./notFound.ts`. Only `./zh-CN.ts` imports it, through
// `./landing.zh-CN.ts`, so only readers of Chinese download it.

import type { notFoundEn } from './notFound';

export const notFoundZh: Record<keyof typeof notFoundEn, string> = {
  'notFound.title': '未找到页面',
  'notFound.body': '此地址没有对应的页面。链接可能不完整，或者页面已经移动。',
  'notFound.home': '前往 Agents',
};
