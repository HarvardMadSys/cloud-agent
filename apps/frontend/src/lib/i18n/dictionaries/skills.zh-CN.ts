// The Chinese for `./skills.ts`. Only `./zh-CN.ts` imports it, so only readers
// of Chinese download it (see `../translate.ts`).

import type { skillsEn } from './skills';

export const skillsZhCN: Record<keyof typeof skillsEn, string> = {
  'skills.title': 'Skills',
  'skills.forThisConversation': '用于这次对话',
  'skills.dismiss': '关闭 Skills 弹窗',
  'skills.manage': '管理 Skills',
  'skills.cancel': '取消',
  'skills.apply': '应用',
  'skills.loading': '正在加载 Skills…',
  'skills.tryAgain': '重试',
  'skills.removed': '已从库中移除。关掉它才能继续。',
  'skills.empty': '在「集成」里添加 Skills，这里才会出现。',
  'skills.atMost': '最多选 {limit} 个 Skill。',
  'skills.oversized': '取消一个 Skill，才能放进合计指令大小的上限。',
  'skills.appliesNext': '从你的下一条消息开始生效。',
  'skills.loadFailed': '无法加载你的 Skills。',
  'skills.startWithDefaults': '{reason}你仍可以使用账户默认设置开始任务。',
  'skills.retryLoading': '重新加载 Skills',
};
