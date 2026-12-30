import type { SetupState } from '@/lib/api/adminConfiguration';

export interface SetupLeft {
  /** What parts of the service need, each with the keys it waits for. */
  groups: { key: string; label: string; missing: { key: string; label: string }[] }[];
  /** What only the deployment's own configuration can give. */
  outside: { key: string; label: string }[];
  /** The keys, without those of parts that nobody has started to set up. */
  keys: ReadonlySet<string>;
  count: number;
}

/** What is left to set up. Null while that is not known. */
export function setupLeft(setup: SetupState | undefined): SetupLeft | null {
  if (!setup) return null;
  const groups = setup.required ? setup.groups.filter((group) => group.needs_setup) : [];
  const outside = setup.required ? setup.bootstrap_missing : [];
  const keys = new Set(groups.flatMap(({ missing }) => missing.map(({ key }) => key)));
  return { groups, outside, keys, count: keys.size + outside.length };
}
