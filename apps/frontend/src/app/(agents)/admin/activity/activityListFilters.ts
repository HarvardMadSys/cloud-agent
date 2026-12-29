import { useState } from 'react';

import { choiceFilter, type ListFilter } from '@/components/features/admin/list/listFilters';
import type { AdminRunFilters } from '@/lib/api/adminRuns';
import type { AgentJobApiState } from '@/lib/api/agents';

import { useAccountNames } from '../accountNames';
import { useServerNames } from '../serverNames';
import { agentName } from '../settings/AgentVersions';
import type { ActivityLevel } from './filters';

const RESULTS: { value: AgentJobApiState | ''; label: string }[] = [
  { value: '', label: 'Any result' },
  { value: 'queued', label: 'Waiting' },
  { value: 'running', label: 'Running' },
  { value: 'succeeded', label: 'Done' },
  { value: 'failed', label: 'Failed' },
  { value: 'cancelled', label: 'Cancelled' },
];

/** What the rows on screen can be held to. */
export interface Seen {
  user_id: string[];
  runtime: string[];
  model: string[];
  repo: string[];
}

const KEYS = ['user_id', 'runtime', 'model', 'repo'] as const;

/** All that the rows have had while the list is open: held to one value, they have only that. */
function useSeen(now: Seen): Seen {
  const [seen, setSeen] = useState(now);
  const add = (key: (typeof KEYS)[number]) => {
    const fresh = [...new Set(now[key])].filter((value) => !seen[key].includes(value));
    return fresh.length ? [...seen[key], ...fresh] : seen[key];
  };
  const all = {
    user_id: add('user_id'),
    runtime: add('runtime'),
    model: add('model'),
    repo: add('repo'),
  };
  if (KEYS.every((key) => all[key] === seen[key])) return seen;
  setSeen(all);
  return all;
}

/** What Activity can be held to besides its search and its views, in the order of the panel. */
export function useActivityFilters(
  level: ActivityLevel,
  filters: AdminRunFilters,
  now: Seen,
  change: (change: Partial<AdminRunFilters>) => void,
): ListFilter[] {
  const seen = useSeen(now);
  const servers = useServerNames();
  const nameOf = useAccountNames([...seen.user_id, filters.user_id]);
  const one = (
    key: 'user_id' | 'runtime' | 'model' | 'host' | 'repo',
    label: string,
    any: string,
    values: string[],
    name: (value: string) => string = (value) => value,
  ) => {
    const value = filters[key] ?? '';
    const offered = value && !values.includes(value) ? [...values, value] : values;
    const options = offered
      .map((option) => ({ value: option, label: name(option) }))
      .sort((a, b) => a.label.localeCompare(b.label));
    return choiceFilter({
      key,
      label,
      value,
      initial: '',
      options: [{ value: '', label: any }, ...options],
      searchable: options.length > 8,
      onChange: (next) => change({ [key]: next || undefined }),
    });
  };
  return [
    choiceFilter({
      key: 'state',
      label: 'Result',
      about:
        level === 'sessions'
          ? 'A task is listed when one of its turns in the period has this result.'
          : undefined,
      value: filters.state ?? '',
      initial: '',
      options: RESULTS,
      onChange: (state) => change({ state: state || undefined }),
    }),
    one('user_id', 'User', 'Any user', seen.user_id, (id) => nameOf(id) ?? id),
    one('runtime', 'Agent', 'Any agent', seen.runtime, agentName),
    one('model', 'Model', 'Any model', seen.model),
    one(
      'host',
      'Server',
      'Any server',
      [...servers.keys()],
      (host) => servers.get(host)?.name ?? host,
    ),
    one('repo', 'Repository', 'Any repository', seen.repo),
  ];
}
