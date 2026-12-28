import type { forkDialogEn } from './forkDialog';

export const forkDialogZhCN: Record<keyof typeof forkDialogEn, string> = {
  'fork.dialog.forkBody': '新任务会从该处继续这段对话。',
  'fork.dialog.rewindBody': '新任务会从这条消息之前继续，这条消息会放在输入框中，供你修改后发送。',
  'fork.dialog.ownFilesThen': '它会得到一份自己的文件副本，内容与该处时一样。这个任务保持不变。',
  'fork.dialog.ownFiles': '它会得到一份自己的文件副本。这个任务保持不变。',
  'fork.dialog.filesUnsaved': '该处的文件没有保存，因此会按现在的样子复制。',
  'fork.dialog.aboutName': '复制的内容',
  'fork.dialog.aboutCopied':
    '未提交的更改会一并复制，已安装的软件包按现在的样子复制。新任务有自己的 Git 分支。',
  'fork.dialog.aboutLeft': '正在运行的程序和打开的终端不会复制。',
  'fork.dialog.joinBody': '它会继续这段对话，并使用与这个任务相同的文件。',
  'fork.dialog.shared':
    '两个任务共用一个工作区：在任一任务中的更改两边都能看到，两边同时运行可能会覆盖彼此的修改。',
  'fork.dialog.confirmFork': 'Fork',
  'fork.dialog.confirmRewind': 'Fork 并编辑',
  'fork.dialog.confirmJoin': '开始对话',
};
