import { useCallback, useEffect, useRef, useState } from 'react';
import { useT } from '@/components/providers';
import { getGlobalEnvironment, listEnvironments } from '@/lib/api/environments';
import type { EnvironmentConfig, ListedEnvironment } from '@/lib/api/environments';
import { getErrorMessage } from '@/lib/utils/errors';

export interface EnvironmentSelection {
  environment_id: string | null;
  environment_revision: number;
  global_revision: number;
}

/** What the owner chose; the name is still shown once the environment is gone. */
interface Chosen {
  id: string;
  name: string;
}
export const NO_ENVIRONMENT: Chosen = { id: '', name: '' };

/** What is chosen once the list has been read: a new environment made from here, or as before. */
function chosenFrom(
  environments: ListedEnvironment[],
  created: string | null,
  previous: Chosen | null,
): Chosen {
  return (
    environments.find((e) => e.id === created) ??
    environments.find((e) => e.id === previous?.id) ??
    // One that is gone stays chosen: the task must not run without it unsaid.
    previous ??
    environments.find((e) => e.is_default) ??
    NO_ENVIRONMENT
  );
}

/**
 * The environments a new task can use in `repo`, and the one chosen. `reread` counts the refusals
 * that said they are not as last read here; each reads them again.
 */
export function useEnvironmentChoice({
  repo,
  temporary,
  reread,
  onChange,
  onStatusChange,
  onSummaryChange,
}: {
  repo: string;
  temporary: boolean;
  reread: number;
  onChange: (selection: EnvironmentSelection | null) => void;
  onStatusChange?: (status: 'loading' | 'ready' | 'error') => void;
  /** The chosen environment's name, and whether it is other than the repository's default. */
  onSummaryChange?: (summary: string, chosen: boolean) => void;
}) {
  const t = useT();
  const [items, setItems] = useState<ListedEnvironment[]>([]);
  const [globals, setGlobals] = useState<EnvironmentConfig | null>(null);
  const [selected, setSelected] = useState(NO_ENVIRONMENT);
  const [error, setError] = useState('');
  const [reload, setReload] = useState(0);
  const initializedRepo = useRef<string | null>(null);
  // An environment created from here is the one the task should use.
  const created = useRef<string | null>(null);
  const scope = temporary ? ':temporary' : repo;
  useEffect(() => {
    let active = true;
    // A later read, such as the one after the editor closes, refreshes the list in place: the
    // buttons that opened the editor stay enabled, so it can give focus back to them.
    if (initializedRepo.current !== scope) {
      initializedRepo.current = null;
      onChange(null);
      setGlobals(null);
    }
    onStatusChange?.(scope ? 'loading' : 'ready');
    setError('');
    if (!scope) return;
    const read = temporary
      ? getGlobalEnvironment().then((result) => ({ environments: [], globals: result }))
      : listEnvironments(repo);
    void read
      .then((result) => {
        if (!active) return;
        const initialLoad = initializedRepo.current !== scope;
        initializedRepo.current = scope;
        onStatusChange?.('ready');
        setItems(result.environments);
        setGlobals(result.globals);
        const made = created.current;
        created.current = null;
        setSelected((previous) =>
          chosenFrom(result.environments, made, initialLoad ? null : previous),
        );
      })
      .catch((e) => {
        if (!active) return;
        setError(getErrorMessage(e));
        // What was read before stays chosen. Without a selection the server would pick the
        // repository's default environment.
        if (initializedRepo.current === scope) {
          onStatusChange?.('ready');
          return;
        }
        onChange(null);
        onStatusChange?.('error');
      });
    return () => {
      active = false;
    };
  }, [repo, scope, temporary, reload, reread, onChange, onStatusChange]);
  const env = items.find((e) => e.id === selected.id);
  const gone = Boolean(globals && selected.id && !env);
  useEffect(() => {
    if (!globals) return;
    const chosen = {
      environment_id: env?.id ?? null,
      environment_revision: env?.revision ?? 0,
      global_revision: globals.revision,
    };
    onChange(gone ? null : chosen);
  }, [globals, env, gone, onChange]);
  useEffect(() => {
    const standard = items.find((e) => e.is_default)?.id ?? '';
    onSummaryChange?.(
      globals ? selected.name || t('environment.none') : '',
      Boolean(globals) && selected.id !== standard,
    );
  }, [globals, selected, items, onSummaryChange, t]);
  const readAgain = useCallback(() => setReload((v) => v + 1), []);
  return { items, globals, selected, setSelected, env, gone, error, created, readAgain };
}
