import { accountAdminZhCN } from './accountAdmin.zh-CN';
import { accountImpactZhCN } from './accountImpact.zh-CN';
import { adminPagesZhCN } from './adminPages.zh-CN';
import { accountValuesZhCN } from './accountValues.zh-CN';
import { countsAdminZhCN } from './countsAdmin.zh-CN';
import { providedModelsAdminZhCN } from './providedModelsAdmin.zh-CN';

/**
 * Chinese strings used only in the admin console (`src/app/(agents)/admin/`). Kept in their own
 * chunk so regular user and public pages never download them (see `../translate.ts`).
 */
export const zhCNAdmin = {
  ...accountAdminZhCN,
  ...accountImpactZhCN,
  ...adminPagesZhCN,
  ...accountValuesZhCN,
  ...countsAdminZhCN,
  ...providedModelsAdminZhCN,
} as const;
