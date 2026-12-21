// The Chinese for `./repositoryCreate.ts`. Only `./zh-CN.ts` imports it,
// so only readers of Chinese download it (see `../translate.ts`).

import type { repositoryCreateEn } from './repositoryCreate';

export const repositoryCreateZhCN: Record<keyof typeof repositoryCreateEn, string> = {
  'repositoryCreate.title': '创建仓库',
  'repositoryCreate.description': '在开始任务前，在你的 GitHub 个人账户中创建仓库。',
  'repositoryCreate.name': '仓库名称',
  'repositoryCreate.repositoryDescription': '描述（可选）',
  'repositoryCreate.visibility': '可见性',
  'repositoryCreate.private': '私有',
  'repositoryCreate.privateDescription': '仅你和获授权的人可以查看。',
  'repositoryCreate.public': '公开',
  'repositoryCreate.publicDescription': '互联网上的任何人都可以查看。',
  'repositoryCreate.readme': '仓库将包含 README，可直接用于第一个任务。',
  'repositoryCreate.cancel': '取消',
  'repositoryCreate.close': '关闭仓库对话框',
  'repositoryCreate.creating': '创建中…',
  'repositoryCreate.failed': '无法创建仓库。',
  'repositoryCreate.successTitle': '仓库已创建',
  'repositoryCreate.accessNeeded': '授予 GitHub App 对此仓库的访问权限，然后刷新以在此使用。',
  'repositoryCreate.refresh': '刷新可用性',
  'repositoryCreate.refreshFailed': '仓库已创建。无法检查可用性，请刷新重试。',
  'repositoryCreate.notAvailable': 'GitHub App 暂时还无法访问此仓库。',
};
