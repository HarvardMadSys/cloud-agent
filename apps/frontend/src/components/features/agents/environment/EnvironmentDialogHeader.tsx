'use client';

import { useT } from '@/components/providers';
import { Select } from '@/components/ui/Select';
import type { EnvironmentConfig, EnvironmentTeam } from '@/lib/api/environments';
import { OwnerSelect } from './OwnerSelect';
import { RemoveIcon } from './VariableEditor';

/** The environment dialog's title: what is edited, its repository and version, and Close. */
export function EnvironmentDialogTitle({
  titleId,
  value,
  global,
  isNew,
  busy,
  requestClose,
}: {
  /** The id the dialog is labelled by. */
  titleId: string;
  value: EnvironmentConfig;
  /** Whether these are the owner's global variables. */
  global: boolean;
  /** Whether the environment is still to be saved for the first time. */
  isNew: boolean;
  busy: boolean;
  requestClose: () => void;
}) {
  const t = useT();
  return (
    <div className="flex items-start justify-between gap-4">
      <div className="min-w-0">
        <h2 id={titleId} className="truncate text-lg font-semibold text-foreground">
          {global ? t('environment.globalVariables') : isNew ? t('environment.new') : value.name}
        </h2>
        <p className="mt-0.5 truncate text-sm text-secondary">
          {global ? t('environment.globalDescription') : value.repo}
          {!isNew ? ` · ${t('environment.versionLabel', { revision: value.revision })}` : ''}
        </p>
      </div>
      <button
        type="button"
        className="ui-icon-button ui-button-ghost shrink-0"
        aria-label={t('environment.close')}
        disabled={busy}
        onClick={requestClose}
      >
        <RemoveIcon />
      </button>
    </div>
  );
}

/**
 * An environment's name and, while it is new, its repository (when it did not
 * come with one) and its owner (when there are teams to choose from).
 */
export function EnvironmentFields({
  initial,
  value,
  isNew,
  readOnly,
  repos,
  teams,
  change,
}: {
  /** The environment as the dialog opened it. */
  initial: EnvironmentConfig;
  value: EnvironmentConfig;
  /** Whether the environment is still to be saved for the first time. */
  isNew: boolean;
  readOnly: boolean;
  /** Repositories a new environment may be for. */
  repos: string[];
  /** Teams a new environment may be created for. */
  teams: EnvironmentTeam[];
  change: (next: EnvironmentConfig) => void;
}) {
  const t = useT();
  return (
    <div className="grid gap-2 sm:grid-cols-2">
      <label className="space-y-1 text-sm">
        <span className="text-secondary">{t('environment.name')}</span>
        <input
          data-environment-name
          className="ui-input w-full"
          placeholder={t('environment.namePlaceholder')}
          value={value.name}
          disabled={readOnly}
          maxLength={80}
          onChange={(e) => change({ ...value, name: e.target.value })}
        />
      </label>
      {isNew && !initial.repo ? (
        <label className="space-y-1 text-sm">
          <span className="text-secondary">{t('environment.repository')}</span>
          <Select
            className="ui-input block w-full"
            value={value.repo ?? ''}
            onValueChange={(repo) => change({ ...value, repo })}
            options={[
              { value: '', label: t('environment.chooseRepository') },
              ...repos.map((r) => ({ value: r, label: r })),
            ]}
          />
        </label>
      ) : null}
      {isNew && teams.length ? (
        <OwnerSelect
          label={t('environment.owner')}
          teams={teams}
          value={value.team?.id ?? ''}
          onChange={(id) =>
            change({ ...value, team: teams.find((item) => item.id === id) ?? null })
          }
        />
      ) : null}
    </div>
  );
}
