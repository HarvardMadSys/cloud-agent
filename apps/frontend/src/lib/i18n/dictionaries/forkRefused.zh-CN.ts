import type { forkRefusedEn } from './forkRefused';

export const forkRefusedZhCN: Record<keyof typeof forkRefusedEn, string> = {
  'fork.refused.room':
    '这台服务器目前没有空间复制这些文件。请稍后再试，或在同一工作区中开始新对话。',
  'fork.refused.diskFull':
    '磁盘空间不足，无法复制这些文件。请稍后再试，或在同一工作区中开始新对话。',
  'fork.refused.tooSlow': '复制文件用时过长。请稍后再试，或在同一工作区中开始新对话。',
  'fork.refused.tooLarge': '文件太多或太大，无法复制。请改为在同一工作区中开始新对话。',
  'fork.refused.notStarted': '沙箱没有响应，因此没有复制文件。请重试。',
  'fork.refused.notWritable':
    '无法将文件恢复到该消息时的状态，因为其中一个文件无法替换。请改为在最新的消息处 Fork，或在同一工作区中开始新对话。',
  'fork.refused.slots':
    '这个任务的工作区中的对话数（包括侧聊）已达上限。请在工作区面板的“侧聊”中删除一个，或删除另一个使用同一工作区的对话，或开始新任务。',
  'fork.refused.workspaceBusy':
    '另一个对话正在这个沙箱中运行，因此现在无法复制文件。请等它结束后再试。',
  'fork.refused.copyUnavailable':
    '这个对话所在的服务器现在无法复制它的文件。请稍后再试，或在同一工作区中开始新对话。',
  'fork.refused.unanswered': '对话的沙箱没有响应，因此已结束这次 Fork。请重试。',
  'fork.refused.givenUp':
    '对话的沙箱没有响应，因此已放弃这次 Fork。在它结束之前，这个对话的新消息和 Fork 都会等待，最多约 15 分钟；如果对话装有插件，最多约 25 分钟。',
  'fork.refused.stillMade':
    '这个对话的一次 Fork 仍在进行。如果它中断了，这个对话会在约 15 分钟内恢复可用；如果装有插件，则在约 25 分钟内。',
  'fork.refused.pointTooFar': '这个对话太长，无法在这条消息处 Fork。请改为在更早的消息处 Fork。',
  'fork.refused.pointUnknown':
    '无法在这条消息处 Fork，因为 Agent 自己的历史与这个对话不一致。你可以继续这个对话。在其他消息处 Fork 可能仍然可行。',
  'fork.refused.pointUnknownEarlier':
    '无法在这条消息处 Fork，因为 Agent 自己的历史与这个对话不一致。你可以继续这个对话。在其他消息处 Fork 可能仍然可行。',
};
