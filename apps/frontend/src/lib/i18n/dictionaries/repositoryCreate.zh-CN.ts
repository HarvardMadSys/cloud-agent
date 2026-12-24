import type { repositoryCreateEn } from './repositoryCreate';

export const repositoryCreateZhCN: Record<keyof typeof repositoryCreateEn, string> = {
  'repositoryCreate.title': '创建仓库',
  'repositoryCreate.name': '仓库名称',
  'repositoryCreate.repositoryDescription': '描述（可选）',
  'repositoryCreate.visibility': '可见性',
  'repositoryCreate.private': '私有',
  'repositoryCreate.public': '公开',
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
