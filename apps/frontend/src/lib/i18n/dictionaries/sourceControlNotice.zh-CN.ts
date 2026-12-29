import type { sourceControlNoticeEn } from './sourceControlNotice';

export const sourceControlNoticeZhCN: Record<keyof typeof sourceControlNoticeEn, string> = {
  'connect.titleTemporarilyUnavailable': 'GitHub 暂时不可用',
  'connect.titleUnreachable': '无法连接 GitHub',
  'connect.titleWithheld': 'GitHub 限制了对你仓库的访问',
  'connect.actionWithheld': '查看原因',
  'connect.titleRepositories': '给 GitHub App 授权仓库',
  'connect.bodyRepositories': '选择 agent 可以工作的仓库，个人仓库和组织仓库都可以。',
  'connect.actionRepositories': '配置仓库权限',
  'connect.bodyTemporarilyUnavailable': '请稍后再试。',
  'connect.titleReading': '正在从 GitHub 读取你的仓库',
  'connect.bodyReading': '读取完成后会显示在这里。',
};
