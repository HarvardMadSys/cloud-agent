// Admin-only provided-model strings live in `providedModelsAdmin.zh-CN.ts` so regular pages never
// download them; only shared user-facing strings stay here.

import type { providedModelsEn } from './providedModels';

type CoreProvidedModelsKey = Exclude<keyof typeof providedModelsEn, `adminModels.${string}`>;

export const providedModelsZhCN: Record<CoreProvidedModelsKey, string> = {
  'provided.title': '可用模型',
};
