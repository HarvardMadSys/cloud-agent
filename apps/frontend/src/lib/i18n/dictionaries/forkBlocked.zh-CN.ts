import type { forkBlockedEn } from './forkBlocked';

export const forkBlockedZhCN: Record<keyof typeof forkBlockedEn, string> = {
  'fork.blocked.running': '请等这次运行结束。',
  'fork.blocked.forking': '正在为这个任务创建 Fork，请等它完成。',
  'fork.blocked.not_succeeded': '这次运行没有成功完成。请从更早的一条回复 Fork。',
  'fork.blocked.runtime': '这个 Agent 不能 Fork 会话。',
  'fork.blocked.subscription': '在你自己的订阅上运行的任务暂时不能 Fork。',
  'fork.blocked.host': '运行这个任务的机器不能 Fork 会话。',
  'fork.blocked.session': 'Agent 保存的会话还不能 Fork。',
  'fork.blocked.workspace': '这个任务没有可以 Fork 的工作区。',
  'fork.blocked.archived': '取消归档这个任务后才能 Fork。',
  'fork.blocked.unknown': '这次运行现在不能 Fork。',
};
