import type { sandboxIncidentsEn } from './sandboxIncidents';

export const sandboxIncidentsZhCN: Record<keyof typeof sandboxIncidentsEn, string> = {
  'sandboxIncident.outOfMemory': '环境内存不足，部分进程已被停止。',
  'sandboxIncident.exited': '环境意外停止，会在你发送下一条消息时重新启动。',
  'sandboxIncident.toolServerFailed': '{alias} 未能启动，因此它的工具不可用。',
  'sandboxIncident.toolServerExited': '{alias} 意外停止，下次使用时会重新启动。',
  'sandboxIncident.aToolServerFailed': '一个工具服务器未能启动，因此它的工具不可用。',
  'sandboxIncident.aToolServerExited': '一个工具服务器意外停止，下次使用时会重新启动。',
  'sandboxIncident.tooLargeToKeep':
    '环境太大，无法保留副本。如果所在服务器关闭，其中的文件会丢失。请推送或下载你需要的内容。',
  'sandboxIncident.noRoomToKeep':
    '环境所在的服务器没有空间保留副本。如果该服务器关闭，其中的文件会丢失。请推送或下载你需要的内容。',
  'sandboxIncident.notKept':
    '未能保留环境的副本。如果所在服务器关闭，其中的文件会丢失。请推送或下载你需要的内容。',
  'sandboxIncident.unknown': '环境出现了问题。',
};
