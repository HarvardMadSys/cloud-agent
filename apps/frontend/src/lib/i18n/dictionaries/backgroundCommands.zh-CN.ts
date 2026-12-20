// The Chinese for `./backgroundCommands.ts`. Only `./zh-CN.ts` imports it, so
// only readers of Chinese download it (see `../translate.ts`).

import type { backgroundCommandsEn } from './backgroundCommands';

export const backgroundCommandsZhCN: Record<keyof typeof backgroundCommandsEn, string> = {
  'backgroundCommands.region': '在后台启动的命令',
  'backgroundCommands.title.one': '1 条命令已在后台启动',
  'backgroundCommands.title.other': '{count} 条命令已在后台启动',
  'backgroundCommands.openTerminal': '打开终端',
  'backgroundCommands.output': '输出：{path}',
  'backgroundCommands.more': '另有 {count} 条',
  'backgroundCommands.status.one':
    '这次运行没有记录它结束，它可能仍在运行。沙箱在一段时间没有活动后会停止，它也随之停止。',
  'backgroundCommands.status.other':
    '这次运行没有记录它们结束，它们可能仍在运行。沙箱在一段时间没有活动后会停止，它们也随之停止。',
  'backgroundCommands.askAgent': '输出文件只有 Agent 能读取，请让 Agent 告诉你输出。',
  'backgroundCommands.checkTerminal': '在终端里运行 ps -ef，可以列出仍在运行的进程。',
};
