// The Chinese for `./appShell.ts`. Only `./zh-CN.ts` imports it, so only
// readers of Chinese download it (see `../translate.ts`).

import type { appShellEn } from './appShell';

export const appShellZhCN: Record<keyof typeof appShellEn, string> = {
  'nav.aria': '产品导航',
  'nav.skipToWorkspace': '跳转到工作区',
  'nav.status': '服务状态',
  'nav.docs': '使用文档',
  'nav.agents': '任务',
  'nav.admin': '管理后台',
  'nav.logOut': '退出登录',
  'nav.logOutFailed': '退出登录失败，你仍处于登录状态，请重试。',
  'nav.switchAccount': '切换账号',
  'session.switchedElsewhere': '你在另一个标签页切换了账号，这个标签页已回到首页。',
  'nav.account': '账号菜单',
  'nav.help': '帮助',
  'nav.docsNamed': '{name} 文档',
  'nav.contact': '联系我们',
  'nav.expandTaskList': '展开任务列表',
  'nav.collapseTaskList': '收起任务列表',
  'nav.expandAdminSections': '展开管理分区',
  'nav.collapseAdminSections': '收起管理分区',
  'nav.resizeAdminSections': '调整管理分区宽度',

  'shell.reconnecting': '正在重新连接…',

  'shell.renderError.title': '无法显示此页面',
  'shell.renderError.body': '页面中的部分内容渲染失败。请重试，或打开其他任务或页面。',

  'admin.aboutPage': '关于{section}',
};
