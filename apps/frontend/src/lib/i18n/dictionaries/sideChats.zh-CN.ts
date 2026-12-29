import type { sideChatsEn } from './sideChats';

export const sideChatsZhCN: Record<keyof typeof sideChatsEn, string> = {
  'sideChats.title': '侧聊',
  'sideChats.titleRunning': '侧聊，{count} 个正在运行',
  'sideChats.running': '{name}，正在运行',
  'sideChats.noWorkspace': '无法打开此侧聊：它的工作区已不存在。你仍可以删除它。',
  'sideChats.stop': '停止{name}',
  'sideChats.delete': '删除{name}',
  'sideChats.deleteTitle': '删除此侧聊？',
  'sideChats.deleteBody': '“{name}”将被永久删除。文件保持不变。',
  'sideChats.deleteYes': '删除',
  'sideChats.deleteNo': '取消',
};
