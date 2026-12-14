// The Chinese for `./environmentActions.ts`. Only `./zh-CN.ts` imports it, so
// only readers of Chinese download it (see `../translate.ts`).

import type { environmentActionsEn } from './environmentActions';

export const environmentActionsZhCN: Record<keyof typeof environmentActionsEn, string> = {
  'environment.actionsHelp':
    '保存常用命令，之后在任务的「环境」面板里一键运行，例如运行测试、启动开发服务器。',
  'environment.noActions': '还没有快捷操作。',
  'environment.actionName': '操作名称',
  'environment.command': '命令',
  'environment.directory': '工作目录',
  'environment.moveUp': '上移',
  'environment.moveDown': '下移',
  'environment.removeAction': '删除操作',
  'environment.addAction': '添加操作',
  'environment.actionLimit': '一个环境最多可有 {number} 个操作。',
  'environment.actionNameRequired': '请为第 {number} 个操作填写名称。',
  'environment.actionNameTaken': '请重命名第 {number} 个操作：第 {first} 个操作已使用这个名称。',
  'environment.actionCommandRequired': '请为第 {number} 个操作填写命令。',
  'environment.actionDirectoryInvalid':
    '第 {number} 个操作的工作目录必须在工作区内：请使用相对路径，例如 . 或 apps/web。',
};
