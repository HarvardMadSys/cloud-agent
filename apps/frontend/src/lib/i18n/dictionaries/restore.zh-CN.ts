import type { restoreEn } from './restore';

export const restoreZhCN: Record<keyof typeof restoreEn, string> = {
  'restore.action': '恢复文件',
  'restore.tip': '把文件恢复到这次运行之前',
  'restore.blocked.archived': '取消归档这个任务后才能恢复文件。',
  'restore.notSaved.other_run': '这次运行之前的文件没有保存：当时另一个任务正在修改它们。',
  'restore.notSaved.stopped': '这次运行之前的文件没有保存：运行被停止了。',
  'restore.notSaved.too_large': '这次运行之前的文件没有保存：文件太大。',
  'restore.notSaved.timed_out': '这次运行之前的文件没有保存：用时过长。',
  'restore.notSaved.failed': '这次运行之前的文件没有保存：出了问题。',
  'restore.cancel': '取消',
  'restore.outdated': '这些文件在那之后又被使用过。请查看现在会有哪些更改。',
  'restore.noAnswer': '无法确定文件是否已恢复。',
  'restore.noLongerSaved': '这些文件已不再保存。只保留最近几次运行的文件。',
};
