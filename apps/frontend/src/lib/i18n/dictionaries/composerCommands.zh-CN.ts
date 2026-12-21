// The Chinese for `./composerCommands.ts`. Only `./zh-CN.ts` imports it,
// so only readers of Chinese download it (see `../translate.ts`).

import type { composerCommandsEn } from './composerCommands';

export const composerCommandsZhCN: Record<keyof typeof composerCommandsEn, string> = {
  'commands.title': '命令',
  'commands.goal': '目标',
  'commands.goalHint': '为长时间运行的任务设置或查看目标',
  'commands.stop': '停止',
  'commands.stopHint': '停止当前运行',
  'commands.retry': '重试',
  'commands.retryHint': '把你的上一条消息再发送一次，作为新的运行',
  'commands.fork': 'Fork',
  'commands.forkHint': '从这次运行开始一个新任务，与它共用工作区',
  'commands.model': '模型',
  'commands.modelHint': '选择下一条消息使用的模型',
  'commands.diff': '差异',
  'commands.diffHint': '打开「更改」，即这个任务整个工作区的差异',
  'commands.export': '导出',
  'commands.exportHint': '下载任务日志',
  'commands.stopIdle': '当前没有正在进行的运行。',
  'commands.stopping': '这次运行已经在停止中。',
  'commands.modelUnavailable': '这个任务现在无法选择模型。',
  'commands.exporting': '正在下载任务日志…',
};
