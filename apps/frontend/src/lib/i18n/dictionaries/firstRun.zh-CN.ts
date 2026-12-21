// The Chinese for `./firstRun.ts`. Only `./zh-CN.ts` imports it, so only
// readers of Chinese download it (see `../translate.ts`).

import type { firstRunEn } from './firstRun';

export const firstRunZhCN: Record<keyof typeof firstRunEn, string> = {
  'firstRun.started': 'Agent 在云端运行，关掉这个页面也会继续；跑完后左边的任务旁会出现蓝点。',
  'firstRun.preparing': '为这个任务创建隔离沙箱。第一次运行会慢一点，之后的运行会复用它。',
  'firstRun.checkedOut': '仓库已经克隆进沙箱，Agent 只改这份副本。',
  'firstRun.workspaceCreated': '沙箱从一个空目录开始，不克隆仓库，也不发布任何东西。',
  'firstRun.doneTitle': '第一个 PR 开好了',
  'firstRun.doneBody':
    '在 GitHub 上审阅，合不合并由你决定。想再改，在下面回复，让 Agent 把改动推到这个 PR。',
};
