import type { pluginsEn } from './plugins';

export const pluginsZhCN: Record<keyof typeof pluginsEn, string> = {
  'plugins.title': '插件',
  'plugins.manage': '管理插件',
  'plugins.unsupported': '{runtime} 不支持插件。请移除所选插件或选择支持插件的 Agent，再启动任务。',
  'plugins.incompatible': '所选插件不适用于 {runtime}。请移除插件或选择添加插件时使用的 Agent。',
};
