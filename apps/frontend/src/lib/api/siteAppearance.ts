import { parseSavedAppearance, type PublicAppearance } from '@/config/site';

import { getJson } from './request';

let sent = 0;
let answered = 0;

/**
 * How the site is saved to look now. Null when that cannot be shown, or when a read that was sent
 * later has already said it.
 */
export async function readAppearance(): Promise<PublicAppearance | null> {
  const mine = (sent += 1);
  const appearance = parseSavedAppearance(await getJson<unknown>('/v1/agent/site-config'));
  if (!appearance || mine < answered) return null;
  answered = mine;
  return appearance;
}
