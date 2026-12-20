// The Chinese for `./taskList.ts`. Only `./zh-CN.ts` imports it, so only
// readers of Chinese download it (see `../translate.ts`).

import type { taskListEn } from './taskList';

export const taskListZhCN: Record<keyof typeof taskListEn, string> = {
  'settings.taskList.title': '任务列表',
  'settings.taskList.foldOnStart': '运行开始时收起任务列表',
  'settings.taskList.foldOnStartHelp':
    '运行的沙箱启动时，任务列表会自动收起，把页面的全部宽度留给这次运行。关闭这个选项时，任务列表保持你离开时的样子。',
};
