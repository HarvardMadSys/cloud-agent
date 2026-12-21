// The Chinese for `./pageTitles.ts`. Only `./zh-CN.ts` imports it, through
// `./landing.zh-CN.ts`, so only readers of Chinese download it.

import type { pageTitlesEn } from './pageTitles';

export const pageTitlesZhCN: Record<keyof typeof pageTitlesEn, string> = {
  'pageTitle.chat': '任务',
  'pageTitle.setup': '管理员设置',
  'pageTitle.admin.overview': '概览 · 管理后台',
  'pageTitle.admin.users': '用户 · 管理后台',
  'pageTitle.admin.servers': '服务器 · 管理后台',
  'pageTitle.admin.sandboxes': '沙箱 · 管理后台',
  'pageTitle.admin.activity': '活动 · 管理后台',
  'pageTitle.admin.usage': '用量 · 管理后台',
  'pageTitle.admin.measurements': '测量 · 管理后台',
  'pageTitle.admin.database': '数据库 · 管理后台',
  'pageTitle.admin.audit': '审计日志 · 管理后台',
  'pageTitle.admin.settings': '设置 · 管理后台',
  'pageTitle.admin.githubApp': 'GitHub App · 管理后台',
  'pageTitle.admin.notFound': '未找到页面 · 管理后台',
};
