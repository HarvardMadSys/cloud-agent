// The Chinese for `./integrations.ts`. Only `./zh-CN.ts` imports it, so only
// readers of Chinese download it (see `../translate.ts`).

import type { integrationsEn } from './integrations';

export const integrationsZhCN: Record<keyof typeof integrationsEn, string> = {
  'integrations.sourceControl': '代码托管',
  'integrations.githubDescription': '连接 GitHub，用于 Agent 任务并增强代码库上下文',
  'integrations.gitlabDescription': '暂不支持在 GitLab 上运行 Agent 任务和合并请求。',
  'integrations.loadingStatus': '正在加载连接状态…',
  'integrations.statusUnavailable': '无法获取连接状态',
  'integrations.loadingProvider': '正在加载 {name}',
  'integrations.unavailable': '不可用',
  'integrations.temporarilyUnavailable': '暂时不可用',
  'integrations.connected': '已连接',
  'integrations.connectedAs': '已连接：{accounts}',
  'integrations.repositories.one': '{count} 个仓库',
  'integrations.repositories.other': '{count} 个仓库',
  'integrations.gitlabDiscoveryOnly': '仅用于发现项目；暂不支持 Agent 任务和合并请求。',
  'integrations.comingSoon': '即将推出',
  'integrations.adminSetup': '需要管理员配置',
  'integrations.connect': '连接',
  'integrations.configureRepositories': '配置仓库',
  'integrations.manage': '管理',
  'integrations.manageProvider': '管理 {name}',
  'integrations.reauthorize': '重新授权 {name}',
  'integrations.disconnectAccount': '断开 {name}',
  'integrations.disconnecting': '正在断开 {name}…',
  'integrations.disconnectConfirm': '断开 {name}？重新连接之前，Agent 将无法使用它。',
  'integrations.disconnect': '断开连接',
  'integrations.cancel': '取消',
  'integrations.connectedNotice': '已连接 {name}。',
  'integrations.disconnectedNotice': '已断开 {name}。',
  'integrations.loadFailed': '无法加载集成。',
  'integrations.disconnectFailed': '无法断开 {name}。',
  'integrations.disconnectIntegrationFailed': '无法断开此集成。',
  'integrations.tryAgain': '重试',
};
