import type { queueStallEn } from './queueStall';

export const queueStallZhCN: Record<keyof typeof queueStallEn, string> = {
  'jobPage.queueStall.title': '暂未开始。',
  'jobPage.queueStall.executionUnconfigured': '管理员在「管理 › 设置」中完成配置后即开始。',
  'jobPage.queueStall.noHost': '目前没有能运行此任务的服务器在线，服务器恢复后即开始。',
  'jobPage.queueStall.serverUpdate': '所在服务器正在更新，更新完成后即开始。',
  'jobPage.queueStall.notStarting': '本服务目前没有任何任务在运行，恢复后即开始。',
  'jobPage.queueStall.diskFull': '服务器有空间保存此对话上次运行后的文件后即开始。',
  'jobPage.queueStall.storageLow':
    '服务器的存储空间或内存不足，无法创建新沙箱。有服务器腾出空间后即开始。',
  'jobPage.queueStall.restoreFailed': '有服务器未能从保存的副本恢复此对话的沙箱。系统会再次尝试。',
  'jobPage.queueStall.serverRemoved': '所在服务器已被移除，只有管理员重新添加该服务器后才会开始。',
  'jobPage.queueStall.serverFull': '正在等待此任务所在的服务器空出位置',
  'jobPage.queueStall.newTask': '要现在继续，请新建任务。',
};
