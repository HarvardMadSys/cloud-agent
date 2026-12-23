import type { temporaryWorkspaceEn } from './temporaryWorkspace';

export const temporaryWorkspaceZhCN: Record<keyof typeof temporaryWorkspaceEn, string> = {
  'temporaryWorkspace.name': '空白项目',
  'temporaryWorkspace.option': '空白项目',
  'temporaryWorkspace.optionHint': '不使用仓库',
  'temporaryWorkspace.deleteNotice': '这个任务没有关联仓库，如不先下载，它的文件会丢失。',
  'temporaryWorkspace.connect': '连接 GitHub 以使用仓库',
  'temporaryWorkspace.download': '下载工作区',
  'temporaryWorkspace.downloadShort': '下载',
  'temporaryWorkspace.downloading': '正在准备下载…',
  'temporaryWorkspace.downloadFailed': '无法下载工作区。{message}',
};
