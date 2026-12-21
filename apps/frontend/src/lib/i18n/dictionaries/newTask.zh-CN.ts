// The Chinese for `./newTask.ts`. Only `./zh-CN.ts` imports it, so only
// readers of Chinese download it (see `../translate.ts`).

import type { newTaskEn } from './newTask';

export const newTaskZhCN: Record<keyof typeof newTaskEn, string> = {
  'composer.heading': '让 Agent 做什么？',
  'composer.subheading': '在隔离沙箱里运行。',
  'composer.subheadingFirstVisit':
    '描述一个任务。Agent 在隔离沙箱里改你仓库的副本，你让它开 PR 时再开。',
  'composer.subheadingTemporary': '描述一个任务。Agent 在一个从空目录开始的隔离沙箱里工作。',
  'composer.placeholder': '描述一个任务，例如：“给设置页加一个深色模式开关”',
  'composer.repository': '项目',
  'composer.repositoryPlaceholder': '选择项目',
  'composer.repositorySearch': '搜索仓库…',
  'composer.repositoryEmpty': '还没有可用的仓库。',
  'composer.repositoryNoMatch': '没有匹配“{query}”的仓库。',
  'composer.repositoryMissing': '给 GitHub App 授权某个仓库之后，它才会出现在这里。',
  'composer.repositoryCreate': '在 GitHub 上创建',
  'composer.repositoryConfigure': '配置仓库权限',
  'composer.repositoryRefresh': '刷新',
  'composer.repositoryRefreshing': '刷新中…',
  'composer.repositoryUnavailable':
    '{repo} 当前不可用：你没有它的访问权限，或者还没把它授权给 GitHub App。请选择其他仓库，或者配置仓库权限。',
  'composer.chooseRepository': '先选择项目',
  'composer.branch': '分支',
  'composer.agent': 'Agent',
  'composer.run': '运行',
  'composer.starting': '启动中…',
  'composer.runTitle': '运行 —— ⏎ 发送,⇧⏎ 换行',
  'composer.keyboardHint': 'Enter 运行 · Shift + Enter 换行',
  'composer.workflowRepository': '选择仓库和分支，或者选择空白项目，从空沙箱开始。',
  'composer.workflowAgent': '选择你想使用的编码 Agent 和模型。',
  'composer.workflowReviewTitle': '审查',
  'composer.workflowReview': '查看进度、审查改动，并继续任务。',
  'composer.loadConfigFailed': '无法加载配置',
  'composer.startFailed': '无法启动任务',

  'connect.titleTemporarilyUnavailable': 'GitHub 暂时不可用',
  'connect.titleRepositories': '给 GitHub App 授权仓库',
  'connect.bodyRepositories':
    'GitHub 已连接。选择 Agent 可以工作的仓库，个人仓库和组织仓库都可以。',
  'connect.actionRepositories': '配置仓库权限',
  'connect.leaving': '正在打开 GitHub…',
  'connect.bodyTemporarilyUnavailable': '仓库访问会自动恢复，请稍后再试。',
};
