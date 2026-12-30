import type { setupRecoveryEn } from './setupRecovery';

export const setupRecoveryZhCN: Record<keyof typeof setupRecoveryEn, string> = {
  'setupRecovery.title': '管理员设置',
  'setupRecovery.description': '请使用部署此服务时提供的恢复令牌。',
  'setupRecovery.token': '管理员恢复令牌',
  'setupRecovery.tokenAbout':
    '令牌仅在此页面打开期间保留。重新加载页面或锁定设置后，令牌即被清除。',
  'setupRecovery.unlock': '解锁设置',
  'setupRecovery.lock': '锁定设置',
  'setupRecovery.signIn': '前往登录',
  'setupRecovery.denied': '恢复令牌未被接受。',
};
