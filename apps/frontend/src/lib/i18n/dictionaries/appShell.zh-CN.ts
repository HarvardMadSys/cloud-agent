import type { appShellEn } from './appShell';

export const appShellZhCN: Record<keyof typeof appShellEn, string> = {
  'nav.skipToWorkspace': '跳转到工作区',
  'nav.status': '服务状态',
  'nav.docs': '使用文档',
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
  'nav.expandTaskListForYou': '展开任务列表，{count} 个待你查看',
  'nav.collapseTaskList': '收起任务列表',
  'nav.expandAdminSections': '展开管理分区',
  'nav.collapseAdminSections': '收起管理分区',
  'nav.resizeAdminSections': '调整管理分区宽度',

  'shell.reconnecting': '正在重新连接…',
  'shell.offline': '离线',

  'shell.renderError.title': '无法显示此页面',
  'shell.renderError.body': '页面中的部分内容渲染失败。请重试，或打开其他任务或页面。',

  'paneResizer.title': '{label}（双击复位）',
};
