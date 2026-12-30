import {
  choiceFilter,
  linkFilter,
  type ListFilter,
} from '@/components/features/admin/list/listFilters';
import type { AdminStartupGroup } from '@/lib/api/adminStartups';

import { agentName, compareAgents } from '../../agents/agentNames';
import { isolationName } from '../../isolation';
import { NOT_RECORDED, versionName } from './presentStartups';
import { pathName } from './startupNames';
import type { StartupSelection } from './startupSelection';

const ANY = '';

/** What the list can be held to besides its views: what the startups of the period have. */
export function startupListFilters(
  groups: AdminStartupGroup[],
  selection: StartupSelection,
  change: (patch: Partial<StartupSelection>) => void,
): ListFilter[] {
  const { agent } = selection;
  const one = (
    key: 'path' | 'agent' | 'version' | 'profile',
    [label, any]: [string, string],
    offered: string[],
    name: (value: string) => string,
    and: Partial<StartupSelection> = {},
  ) => {
    const value = selection[key] ?? ANY;
    const values = new Set(value === ANY ? offered : [...offered, value]);
    return choiceFilter({
      key,
      label,
      value,
      initial: ANY,
      options: [
        { value: ANY, label: any },
        ...[...values].map((option) => ({ value: option, label: name(option) })),
      ],
      searchable: values.size > 8,
      onChange: (next) => change({ [key]: next || null, ...and }),
    });
  };
  const versions = groups
    .filter(({ runtime }) => agent === null || runtime === agent)
    .map(({ runtime_version }) => runtime_version ?? NOT_RECORDED)
    .sort((a, b) => b.localeCompare(a, 'en', { numeric: true }));
  const filters: ListFilter[] = [
    one(
      'path',
      ['Path', 'Any path'],
      groups.map(({ path }) => path ?? NOT_RECORDED),
      (path) => pathName(path === NOT_RECORDED ? null : path),
    ),
    one(
      'agent',
      ['Agent', 'Any agent'],
      groups.map(({ runtime }) => runtime).sort(compareAgents),
      agentName,
      // A version is one of the agent's own.
      { version: null },
    ),
    one('version', ['Agent version', 'Any version'], versions, (version) =>
      version === NOT_RECORDED ? 'Not recorded' : versionName(version),
    ),
    one(
      'profile',
      ['Isolation', 'Any isolation'],
      groups.map(({ execution_profile }) => execution_profile),
      isolationName,
    ),
  ];
  const linked = (key: 'turn' | 'task', label: string) => {
    const applied = selection[key];
    if (applied !== null)
      filters.push(linkFilter({ key, label, applied, onRemove: () => change({ [key]: null }) }));
  };
  linked('turn', 'Turn');
  linked('task', 'Task');
  return filters;
}
