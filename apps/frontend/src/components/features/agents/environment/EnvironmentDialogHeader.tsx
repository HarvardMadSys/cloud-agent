'use client';

import Link, { type LinkProps } from 'next/link';
import { useRouter } from 'next/navigation';
import { FormField, FIELD_LABEL } from '@/components/ui/FormField';
import { useT } from '@/components/providers';
import type { Translator } from '@/lib/i18n/translate';
import { Select } from '@/components/ui/Select';
import type { EnvironmentConfig, EnvironmentTeam } from '@/lib/api/environments';
import { MAX_ENVIRONMENT_NAME, stillOffered } from './emptyEnvironment';
import { OwnerSelect } from './OwnerSelect';

/** The dialog's title and the line under it: what is edited, its repository and its version. */
export function environmentHeading(t: Translator, value: EnvironmentConfig) {
  const global = value.repo === null;
  const version = value.id ? t('environment.versionLabel', { revision: value.revision }) : null;
  const named = value.id ? value.name : t('environment.new');
  return {
    title: global ? t('environment.globalVariables') : named,
    description: [value.repo, version].filter(Boolean).join(' · ') || undefined,
  };
}

/** The form of a new environment, without a repository or team that a newer list no longer has. */
export function withChoicesOffered(
  value: EnvironmentConfig,
  initial: EnvironmentConfig,
  repos: string[],
  teams: EnvironmentTeam[],
): EnvironmentConfig {
  if (value.id || value.repo === null) return value;
  const team = teams.find(({ id }) => id === value.team?.id) ?? null;
  return { ...value, repo: initial.repo || stillOffered(value.repo, repos), team };
}

/**
 * A link out of the dialog is about to be followed. `preventDefault` keeps the dialog, and `go`
 * then follows the link after all. A press that opens another tab leaves nothing and is not told.
 */
type Leave = (event: Parameters<NonNullable<LinkProps['onNavigate']>>[0], go: () => void) => void;

function ConnectGitHub({ onLeave }: { onLeave: Leave }) {
  const t = useT();
  const router = useRouter();
  const href = '/settings/integrations';
  return (
    <Link
      href={href}
      onNavigate={(event) => onLeave(event, () => router.push(href))}
      className="ui-link"
    >
      {t('temporaryWorkspace.connect')}
    </Link>
  );
}

/** Without GitHub there is nothing to choose from: a way to connect it takes the list's place. */
function RepositoryField({
  value,
  repos,
  githubConnected,
  onChange,
  onLeave,
}: {
  value: string;
  repos: string[];
  githubConnected: boolean;
  onChange: (repo: string) => void;
  onLeave: Leave;
}) {
  const t = useT();
  if (!githubConnected && !repos.length)
    return (
      <div className="space-y-1.5 text-sm">
        <p className={FIELD_LABEL}>{t('environment.repository')}</p>
        <ConnectGitHub onLeave={onLeave} />
      </div>
    );
  return (
    <FormField label={t('environment.repository')}>
      <Select
        className="ui-input block w-full"
        value={value}
        onValueChange={onChange}
        options={[
          { value: '', label: t('environment.chooseRepository') },
          ...repos.map((r) => ({ value: r, label: r })),
        ]}
      />
    </FormField>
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
  githubConnected,
  teams,
  change,
  onLeave,
}: {
  /** The environment as the dialog opened it. */
  initial: EnvironmentConfig;
  value: EnvironmentConfig;
  /** Whether the environment is still to be saved for the first time. */
  isNew: boolean;
  readOnly: boolean;
  /** Repositories a new environment may be for. */
  repos: string[];
  githubConnected: boolean;
  /** Teams a new environment may be created for. */
  teams: EnvironmentTeam[];
  change: (next: EnvironmentConfig) => void;
  onLeave: Leave;
}) {
  const t = useT();
  return (
    <div className="grid gap-2 sm:grid-cols-2">
      <FormField label={t('environment.name')}>
        <input
          data-environment-name
          className="ui-input w-full"
          placeholder={t('environment.namePlaceholder')}
          value={value.name}
          disabled={readOnly}
          maxLength={MAX_ENVIRONMENT_NAME}
          onChange={(e) => change({ ...value, name: e.target.value })}
        />
      </FormField>
      {isNew && !initial.repo ? (
        <RepositoryField
          value={value.repo ?? ''}
          repos={repos}
          githubConnected={githubConnected}
          onChange={(repo) => change({ ...value, repo })}
          onLeave={onLeave}
        />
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
