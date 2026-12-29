import { useRef } from 'react';
import { useT } from '@/components/providers';
import { getEnvironmentHistory } from '@/lib/api/environments';
import type { EnvironmentConfig } from '@/lib/api/environments';
import type { Translator } from '@/lib/i18n/translate';
import { APIError, Refusal } from '@/lib/utils/errors';
import { savedForm, type EnvironmentForm } from './keepTyped';
import { rebaseForm, type Rebased } from './rebaseForm';
import { SCRIPTS } from './ScriptsTab';

const LABELS = {
  name: 'environment.name',
  actions: 'environment.tab.actions',
  ...(Object.fromEntries(SCRIPTS.map(([field, label]) => [field, label])) as {
    [Script in (typeof SCRIPTS)[number] as Script[0]]: Script[1];
  }),
} as const;

const refusedWith = (cause: unknown, status: number) =>
  cause instanceof APIError && cause.statusCode === status;

function notice(t: Translator, revision: number, rebased: Rebased) {
  const { fields, variables, secrets, removed, unsure } = rebased;
  const both = [...fields.map((field) => t(LABELS[field])), ...variables].join(', ');
  return [
    t('environment.savedElsewhere', { revision }),
    both && t('environment.changedInBoth', { fields: both }),
    unsure.length > 0 && t('environment.unsureSecrets', { names: unsure.join(', ') }),
    secrets.length > 0 && t('environment.secretsElsewhere', { names: secrets.join(', ') }),
    removed.length > 0 && t('environment.secretsRemoved', { names: removed.join(', ') }),
  ]
    .filter(Boolean)
    .join('\n');
}

/**
 * For the requests of the dialog that name the version it was edited from. When another version was
 * saved since, `onNewest` moves the form to it and fails with a notice of what to look at; nothing
 * is sent until the owner asks again.
 */
export function useNewestVersion(
  initial: EnvironmentForm,
  form: { current: EnvironmentForm },
  show: (form: EnvironmentForm) => void,
) {
  const t = useT();
  /** The form as it was last saved or read. */
  const base = useRef(initial);

  async function onNewest<T>(request: Promise<T>): Promise<T> {
    try {
      return await request;
    } catch (cause) {
      const { id, repo, revision } = base.current.value;
      const global = repo === null;
      if (id && refusedWith(cause, 404)) throw new Refusal('environment.goneElsewhere');
      // A new environment has no version: its name is taken.
      if (!refusedWith(cause, 409) || (!id && !global)) throw cause;
      const { versions } = await getEnvironmentHistory(id ?? '', global).catch((unread) => {
        throw refusedWith(unread, 404) ? new Refusal('environment.goneElsewhere') : unread;
      });
      const newest: EnvironmentConfig | undefined = versions[0];
      if (newest?.archived) throw new Refusal('environment.goneElsewhere');
      if (!newest || newest.revision <= revision) throw cause;
      const since = versions.filter((version) => version.revision > revision);
      const changes = since.flatMap((version) => version.changes);
      // It holds 50 versions, and a restore names no variables.
      const complete =
        since.length < versions.length && !changes.some(({ operation }) => operation === 'restore');
      const replaced = changes.flatMap(({ operation, secret, name }) =>
        operation === 'replace' && secret && name ? [name] : [],
      );
      const fresh = savedForm(newest);
      const rebased = rebaseForm(base.current, form.current, fresh, new Set(replaced), complete);
      base.current = fresh;
      show(rebased.form);
      throw new Error(notice(t, newest.revision, rebased));
    }
  }
  return { base, onNewest };
}
