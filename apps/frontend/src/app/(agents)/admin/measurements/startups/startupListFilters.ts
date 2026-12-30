import {
  choiceFilter,
  linkFilter,
  type ListFilter,
} from '@/components/features/admin/list/listFilters';
import type { AdminStartup } from '@/lib/api/adminStartups';

import { agentName, compareAgents } from '../../agents/agentNames';
import { isolationName } from '../../isolation';
import { NOT_RECORDED, versionName } from './presentStartups';
import { pathName } from './startupNames';
import type { StartupSelection } from './startupSelection';

const ANY = '';

/** Startups, or groups of them, by what the filters go by. */
type Known = Pick<AdminStartup, 'path' | 'runtime' | 'runtime_version' | 'execution_profile'>;

/** What the list can be held to besides its views: what `known` has. */
export function startupListFilters(
  known: Known[],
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
  const versions = known
    .filter(({ runtime }) => agent === null || runtime === agent)
    .map(({ runtime_version }) => runtime_version ?? NOT_RECORDED)
    .sort((a, b) => b.localeCompare(a, 'en', { numeric: true }));
  const filters: ListFilter[] = [
    one(
      'path',
      ['Path', 'Any path'],
      known.map(({ path }) => path ?? NOT_RECORDED),
      (path) => pathName(path === NOT_RECORDED ? null : path),
    ),
    one(
      'agent',
      ['Agent', 'Any agent'],
      known.map(({ runtime }) => runtime).sort(compareAgents),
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
      known.map(({ execution_profile }) => execution_profile),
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
