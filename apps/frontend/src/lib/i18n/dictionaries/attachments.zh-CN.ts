// The Chinese for `./attachments.ts`. Only `./zh-CN.ts` imports it, so only
// readers of Chinese download it (see `../translate.ts`).

import type { attachmentsEn } from './attachments';

export const attachmentsZhCN: Record<keyof typeof attachmentsEn, string> = {
  'attach.uploading': '上传中…',
  'attach.fileCount': '{count} 个文件',
  'attach.remove': '移除 {name}',
  'attach.dropUnreadableOne': '1 个拖入的项目无法读取，未附加。',
  'attach.dropUnreadable': '{count} 个拖入的项目无法读取，未附加。',
  'attach.dropTooDeepOne': '1 个拖入的项目嵌套超过 {depth} 层文件夹，未附加。',
  'attach.dropTooDeep': '{count} 个拖入的项目嵌套超过 {depth} 层文件夹，未附加。',
  'attach.errorPath': '路径不可用',
  'attach.errorEmpty': '空文件，未附加',
  'attach.errorFileTooLarge': '超过 {limit}，未附加',
  'attach.errorTotalTooLarge': '超过合计 {limit}，未附加',
  'attach.errorTooMany': '超过 {limit} 个文件，未附加',
  'attach.dropFailed': '无法读取拖入的文件',
};
