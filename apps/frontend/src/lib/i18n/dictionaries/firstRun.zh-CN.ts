import type { firstRunEn } from './firstRun';

export const firstRunZhCN: Record<keyof typeof firstRunEn, string> = {
  'firstRun.started': '关掉这个页面 agent 也会继续；跑完后左边的任务旁会出现蓝点。',
  'firstRun.preparing': '正在为这个任务创建沙箱；之后的运行会复用它，启动更快。',
  'firstRun.checkedOut': '仓库已经克隆进沙箱，agent 只改这份副本。',
  'firstRun.workspaceCreated': '沙箱从一个空目录开始。',
  'firstRun.doneTitle': '第一个 PR 开好了',
  'firstRun.doneBody': '在 GitHub 上审阅并合并，或在下面回复要求修改。',
};
