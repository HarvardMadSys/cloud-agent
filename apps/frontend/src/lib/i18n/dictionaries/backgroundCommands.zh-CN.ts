import type { backgroundCommandsEn } from './backgroundCommands';

export const backgroundCommandsZhCN: Record<keyof typeof backgroundCommandsEn, string> = {
  'backgroundCommands.region': '在后台启动的命令',
  'backgroundCommands.title.one': '1 条命令已在后台启动',
  'backgroundCommands.title.other': '{count} 条命令已在后台启动',
  'backgroundCommands.openTerminal': '打开终端',
  'backgroundCommands.output': '输出：{path}',
  'backgroundCommands.more': '另有 {count} 条',
  'backgroundCommands.status.one': '这次运行没有记录它结束，它可能仍在运行。',
  'backgroundCommands.status.other': '这次运行没有记录它们结束，它们可能仍在运行。',
  'backgroundCommands.stopped.one': '运行停止时，它也随之结束。',
  'backgroundCommands.stopped.other': '运行停止时，它们也随之结束。',
  'backgroundCommands.asleep.one': '它已不再运行，因为沙箱已停止。',
  'backgroundCommands.asleep.other': '它们已不再运行，因为沙箱已停止。',
  'backgroundCommands.archived': '任务归档后，它的后台命令会停止。',
  'backgroundCommands.askAgent': '输出文件只有 Agent 能读取。',
};
