// The Chinese for `./counts.ts`. Chinese counts have one form, so the string
// for one reads like the string for any other number.

import type { countsEn } from './counts';

export const countsZhCN: Record<keyof typeof countsEn, string> = {
  'environment.variableCountOne': '1 个变量',
  'environment.variableCount': '{count} 个变量',
  'environment.confirmImportOne': '导入 1 个变量',
  'environment.confirmImport': '导入 {count} 个变量',
  'teams.memberCountOne': '1 名成员',
  'teams.memberCount': '{count} 名成员',
};
