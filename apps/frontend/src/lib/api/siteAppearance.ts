import { parseSavedAppearance, type PublicAppearance } from '@/config/site';

import { getJson } from './request';

/** How the site is saved to look now, or null when that cannot be shown. */
export const readAppearance = async (): Promise<PublicAppearance | null> =>
  parseSavedAppearance(await getJson<unknown>('/v1/agent/site-config'));
