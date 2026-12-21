// The Chinese for `./temporaryWorkspace.ts`. Only `./zh-CN.ts` imports it,
// so only readers of Chinese download it (see `../translate.ts`).

import type { temporaryWorkspaceEn } from './temporaryWorkspace';

export const temporaryWorkspaceZhCN: Record<keyof typeof temporaryWorkspaceEn, string> = {
  'temporaryWorkspace.name': '空白项目',
  'temporaryWorkspace.option': '空白项目',
  'temporaryWorkspace.optionHint':
    '不关联仓库，直接开始任务。文件保存在这个任务的工作区，不会同步到 GitHub。',
  'temporaryWorkspace.deleteNotice':
    '这个任务没有关联仓库，文件只保存在它的工作区，会随任务一起删除。如需保留，请先下载。',
  'temporaryWorkspace.connect': '连接 GitHub 以使用仓库',
  'temporaryWorkspace.download': '下载工作区',
  'temporaryWorkspace.downloading': '正在准备下载…',
  'temporaryWorkspace.downloadFailed': '无法下载工作区。{message}',
};
