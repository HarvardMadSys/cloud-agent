import type { Change } from '@/components/features/admin/values/types';
import { idOf } from '@/components/features/admin/values/words';
import type { Configuration } from '@/lib/api/adminConfiguration';

import type { Catalogue } from './catalogue';

const LABEL = '[a-z0-9](?:[a-z0-9-]*[a-z0-9])?';
const DOMAIN = new RegExp(`^${LABEL}(?:\\.${LABEL})+$`);
const LONGEST = 253;

/** Whether the server would take `entry`, which it makes lowercase and without a last dot. */
function isDomain(entry: string): boolean {
  // It knows an international domain by its `xn--` form, which is not worked out here.
  if (/[^\x20-\x7e]/.test(entry)) return true;
  const domain = entry.toLowerCase().replace(/\.+$/, '').replace(/^\*\./, '');
  return DOMAIN.test(domain) && domain.length <= LONGEST;
}

/** The entries of the list of domains that `configuration` has. */
export function listedDomains({ pages, documents }: Configuration): string[] {
  const settings = pages.flatMap(({ groups }) => groups.flatMap((group) => group.settings));
  const lists = settings.filter(({ entries }) => entries === 'domain');
  return lists
    .flatMap(({ document, key }) =>
      String(documents[document]?.settings[key]?.value ?? '').split(','),
    )
    .map((entry) => entry.trim())
    .filter(Boolean);
}

/** A domain as the server compares it: an international one in its `xn--` form. */
function comparable(domain: string): string {
  try {
    return new URL(`https://${domain}`).hostname;
  } catch {
    return domain.toLowerCase();
  }
}

/** Whether the list has a domain. A wildcard entry has the domains under it, and not itself. */
export function onDomainList(domain: string, entries: string[]): boolean {
  const own = comparable(domain);
  return entries.some((entry) =>
    entry.startsWith('*.')
      ? own.endsWith(`.${comparable(entry.slice(2))}`)
      : own === comparable(entry),
  );
}

/** Why a list of domains cannot be saved, in the server's words, said as an entry is added. */
export function domainsRefused(
  changes: Change[],
  { definitions }: Pick<Catalogue, 'definitions'>,
): Record<string, string> {
  const found: Record<string, string> = {};
  for (const change of changes) {
    const id = idOf(change);
    if (definitions.get(id)?.entries !== 'domain' || !Array.isArray(change.to)) continue;
    const wrong = change.to.find((entry) => !isDomain(entry));
    if (wrong === undefined) continue;
    const shown = wrong.length > 80 ? `${wrong.slice(0, 80)}…` : wrong;
    found[id] = `“${shown}” is not a domain. Enter a domain such as example.edu or *.example.edu.`;
  }
  return found;
}
