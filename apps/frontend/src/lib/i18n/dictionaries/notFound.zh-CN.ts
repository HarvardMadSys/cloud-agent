// The Chinese for `./notFound.ts`. Only `./zh-CN.ts` imports it, so only
// readers of Chinese download it (see `../translate.ts`), and the server's
// `../signedOutStrings.server.ts`, which sends it with a signed-out page.

import type { notFoundEn } from './notFound';

export const notFoundZhCN: Record<keyof typeof notFoundEn, string> = {
  'notFound.title': '未找到页面',
  'notFound.body': '此地址没有对应的页面。链接可能不完整，或者页面已经移动。',
  'notFound.home': '前往任务',
};
