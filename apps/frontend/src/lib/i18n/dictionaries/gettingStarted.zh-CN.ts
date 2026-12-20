// The Chinese for `./gettingStarted.ts`. Only `./zh-CN.ts` imports it, so only
// readers of Chinese download it (see `../translate.ts`).

import type { gettingStartedEn } from './gettingStarted';

export const gettingStartedZhCN: Record<keyof typeof gettingStartedEn, string> = {
  'gettingStarted.title': '新手指引',
  'gettingStarted.progress': '{done}/{total}',
  'gettingStarted.skip': '跳过',
  'gettingStarted.hidden': '已隐藏，可在「设置」里找回',
  'gettingStarted.undo': '撤销',
  'gettingStarted.model': '连接模型',
  'gettingStarted.connect': '连接 GitHub',
  'gettingStarted.repository': '授权一个仓库',
  'gettingStarted.firstTask': '跑第一个任务',
  'gettingStarted.stepDone': '{step}，已完成',
  'gettingStarted.connectAbout':
    '在 GitHub 上授权 {app_name} 后，Agent 可以以你的身份推送分支、开 PR，且只限每个任务所在的仓库。',
  'gettingStarted.repositoryAbout':
    '在 GitHub 上选择 {app_name} 可以使用的仓库，个人仓库和组织仓库都可以。之后随时可以在 GitHub 上修改。',
  'gettingStarted.continueToGitHub': '前往 GitHub',
};
