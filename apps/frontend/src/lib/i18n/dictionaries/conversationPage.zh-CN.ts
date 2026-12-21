// The Chinese for `./conversationPage.ts`. Only `./zh-CN.ts` imports it,
// through `./conversationActivity.zh-CN.ts`, so only readers of Chinese
// download it.

import type { conversationPageEn } from './conversationPage';

export const conversationPageZhCN: Record<keyof typeof conversationPageEn, string> = {
  'conversationPage.progress': '任务进度',
  'conversationPage.activity': 'Agent 活动',
  'conversationPage.usage': '用量',
  'conversationPage.runUsage': '本次运行用量',
  'conversationPage.modelCalls.one': '{count} 次模型调用',
  'conversationPage.modelCalls.other': '{count} 次模型调用',
  'conversationPage.inputTokens': '输入 {count} Token',
  'conversationPage.outputTokens': '输出 {count} Token',
  'conversationPage.reportedByAgent': '由 Agent 上报。',
  'conversationPage.reportedByAgentTitle':
    '只统计 Agent 能归到这次运行的模型调用；这次运行结束后仍在继续的 Codex 子智能体工作不计入。',
  'conversationPage.forkedFrom': 'Fork 自',
  'conversationPage.forkFailed': '无法 Fork 这个任务',
  'fork.dialog.forkTitle': '要 Fork 这个任务吗？',
  'fork.dialog.rewindTitle': '要编辑并回退吗？',
  'fork.dialog.forkBody': '新任务会从那个位置接着这段对话，并带有 Agent 会话的一份副本。',
  'fork.dialog.rewindBody':
    '新任务会从这条消息之前接着这段对话，这条消息会放在它的输入框里，供你编辑后发送。',
  'fork.dialog.shared':
    '两个任务共用一个工作区：同样的文件和 Git 仓库。在任一任务里做的改动都会出现在两边，两边同时运行时可能覆盖彼此的编辑。',
  'fork.dialog.rewindFiles': '回退不会撤销文件改动。文件保持现在的样子，包括那之后做的改动。',
  'fork.dialog.cancel': '取消',
  'fork.dialog.confirmFork': 'Fork',
  'fork.dialog.confirmRewind': 'Fork 并编辑',
  'fork.creating': '正在创建 Fork…',
  'fork.ready': 'Fork 已创建',
  'fork.open': '打开 Fork',
  'fork.wait': '正在创建一个 Fork，请等它完成。',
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
  'fork.sharedWorkspace': '共用工作区',
  'fork.sharedWorkspaceTitle':
    '这个任务是“{title}”的 Fork。两者使用同样的文件和 Git 仓库，一边的改动会出现在另一边。',
  'fork.sharedWorkspaceTitleAnother':
    '这个任务是一个 Fork。它和来源任务使用同样的文件和 Git 仓库，一边的改动会出现在另一边。',
  'fork.from': 'Fork 自“{title}”',
  'fork.fromAnother': 'Fork 自另一个任务',
  'fork.fromDeleted': 'Fork 自一个已删除的任务',
  'fork.atTurn': '第 {turn} 轮',
  'fork.inheritedNote': '上面的步骤属于那个任务，截至 Fork 的位置。',
  'fork.inheritedLoading': '正在加载这个 Fork 接续的步骤…',
  'fork.inheritedUnavailable': '无法加载这个 Fork 接续的步骤。原任务里仍然有它们。',
  'fork.inheritedPartial':
    '无法加载这个 Fork 接续的最早那些步骤。上面是其余的步骤，截至 Fork 的位置。',
  'fork.retry': '重试',
  'fork.openParent': '打开原任务',
  'conversationPage.stopFailed': '无法停止这次运行',
  'conversationPage.loadingTerminal': '正在加载终端…',
  'conversationPage.loadingFiles': '正在加载文件…',
  'conversationPage.loadingTrajectory': '正在加载轨迹…',
  'conversationPage.loadingDetails': '正在加载详情…',
  'conversationPage.loadingChanges': '正在加载改动…',
  'conversationPage.loadingSideChat': '正在加载侧聊…',
};
