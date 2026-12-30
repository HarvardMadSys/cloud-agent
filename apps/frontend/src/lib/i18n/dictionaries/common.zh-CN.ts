import type { commonEn } from './common';

export const commonZhCN: Record<keyof typeof commonEn, string> = {
  'common.loading': '加载中…',
  'common.about': '关于{name}',
  'common.moreInformation': '更多信息',
  'common.retry': '重试',
  'common.opensInNewTab': '（在新标签页中打开）',
  'common.refreshFailed': '刷新失败，正在显示上次成功读取的内容。',
  'common.failed': '出了点问题，请重试。',
  'common.partFailed': '这部分内容加载失败。请检查网络连接，或重新加载页面。',
  'common.networkError': '网络错误，请检查网络连接。',
  'common.tooManyRequests': '请求过于频繁，请稍后再试。',
  'common.timedOut': '请求超时，请重试。',
  'common.unavailable': '服务暂时不可用，请稍后再试。',
  'common.serverError': '服务器出错，请稍后再试。',
  'common.unknownError': '发生未知错误，请重试。',
  'common.nextColumns': '显示后面的列',
  'common.remainingColumns': '显示其余的列',
  'common.firstColumns': '回到前面的列',
  'integrations.refused.busy': '之前的连接更改仍在进行中。这次没有做任何更改，请一分钟后重试。',
  'integrations.refused.connectBusy':
    '之前的连接更改仍在进行中。这次没有做任何更改，请一分钟后重新开始连接。',
  'integrations.refused.expired': '代码托管授权已过期或无效。',
  'integrations.refused.failed': '无法完成代码托管授权，请重试。',
};
