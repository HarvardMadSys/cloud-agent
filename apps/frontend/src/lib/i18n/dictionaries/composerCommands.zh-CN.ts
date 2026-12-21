// The Chinese for `./composerCommands.ts`. Only `./zh-CN.ts` imports it,
// so only readers of Chinese download it (see `../translate.ts`).

import type { composerCommandsEn } from './composerCommands';

export const composerCommandsZhCN: Record<keyof typeof composerCommandsEn, string> = {
  'commands.title': '命令',
  'commands.goal': '目标',
  'commands.goalHint': '为长时间运行的任务设置或查看目标',
};
