import type { TranslationKey } from './en';
import { zhCNAdmin } from './zh-CN-admin';
import { zhCNCore } from './zh-CN-core';

/**
 * Typed as a total map, so a new English string breaks the build here until it is translated.
 * "Agent" stays in English, as the team says it.
 *
 * Runtime callers fetch `zh-CN-core.ts` on user pages and `zh-CN-admin.ts` only when the admin
 * console mounts (see `../translate.ts`).
 */
export const zhCN: Record<TranslationKey, string> = {
  ...zhCNCore,
  ...zhCNAdmin,
};
