'use client';

import { Disclosure } from '@/components/ui/Disclosure';
import { useId, useState, type ReactNode } from 'react';
import { useT } from '@/components/providers';
import { DialogFrame } from '@/components/ui/DialogFrame';
import type { EnvironmentConfig, EnvironmentVariable } from '@/lib/api/environments';
import { DeferredEnvironmentDialog } from './DeferredEnvironmentDialog';
import {
  NO_ENVIRONMENT,
  useEnvironmentChoice,
  type EnvironmentSelection,
} from './useEnvironmentChoice';
import { emptyEnvironment } from './emptyEnvironment';
import { TeamBadge, TestBadge, variableCount } from './EnvironmentStatus';
import { Badge } from '@/components/ui/Badge';
import { useLoadWhen } from '@/lib/onDemand';
import { RetryNotice } from '@/components/ui/RetryNotice';
import { LoadingLine } from '@/components/ui/LoadingLine';
import { CodeBox } from '@/components/ui/CodeBox';

/**
 * What the task will run with, after an environment's variables replace global ones. A team
 * environment's installation is the team's alone, so your install-only globals do not reach it.
 */
function EffectiveConfiguration({
  globals,
  environment,
}: {
  globals: EnvironmentConfig;
  environment?: EnvironmentConfig;
}) {
  const t = useT();
  const effective = new Map<string, EnvironmentVariable & { from: string }>(
    globals.variables
      .filter((v) => !environment?.team || v.phase !== 'setup')
      .map((v) => [v.name, { ...v, from: t('environment.sourceGlobal') }]),
  );
  environment?.variables.forEach((v) => effective.set(v.name, { ...v, from: environment.name }));
  const scripts = (
    [
      ['setup_script', 'environment.installScript'],
      ['start_script', 'environment.startScript'],
    ] as const
  ).filter(([key]) => environment?.[key]);
  return (
    <div className="space-y-3">
      {effective.size ? (
        <ul className="divide-y divide-border rounded-lg border border-border text-xs">
          {Array.from(effective.values()).map((v) => (
            <li key={v.name} className="flex items-center gap-3 px-3 py-1.5">
              <code className="min-w-0 flex-1 truncate text-foreground">{v.name}</code>
              <span className="text-secondary">
                {v.secret ? t('environment.secret') : t('environment.ordinary')}
              </span>
              <span className="w-24 truncate text-right text-secondary" title={v.from}>
                {v.from}
              </span>
            </li>
          ))}
        </ul>
      ) : (
        <p className="text-xs text-secondary">{t('environment.noVariables')}</p>
      )}
      {scripts.map(([key, label]) => (
        <div key={key}>
          <p className="mb-1 text-xs text-secondary">{t(label)}</p>
          <CodeBox label={t(label)} height="sm">
            {environment![key]}
          </CodeBox>
        </div>
      ))}
    </div>
  );
}

/** The environments could not be read, or the one chosen, `gone`, is no longer there. */
function ChoiceNotice({
  error,
  gone,
  onRetry,
  onChoose,
}: {
  error: string;
  gone: string | null;
  onRetry: () => void;
  onChoose?: () => void;
}) {
  const t = useT();
  if (error)
    return (
      <RetryNotice
        className="text-sm"
        message={`${t('environment.loadFailed')} ${error}`}
        onRetry={onRetry}
      />
    );
  if (gone === null) return null;
  return (
    <RetryNotice
      className="text-sm"
      message={t('environment.gone', { name: gone })}
      label={t('environment.choose')}
      onRetry={onChoose}
    />
  );
}

export function EnvironmentPicker({
  repo,
  temporary = false,
  open,
  reread = 0,
  onOpen,
  onClose,
  onChange,
  onStatusChange,
  onSummaryChange,
}: {
  repo: string;
  /**
   * Environments belong to one repository, so a temporary workspace runs on the platform's base
   * with the owner's global variables.
   */
  temporary?: boolean;
  open: boolean;
  /** Counts the refusals that said the environments are not as last read here. */
  reread?: number;
  onOpen?: () => void;
  onClose: () => void;
  onChange: (selection: EnvironmentSelection | null) => void;
  onStatusChange?: (status: 'loading' | 'ready' | 'error') => void;
  /** The selected environment's name, and whether it is other than the repository's default. */
  onSummaryChange?: (summary: string, chosen: boolean) => void;
}) {
  const t = useT();
  const titleId = useId();
  const { items, globals, selected, setSelected, env, gone, error, created, readAgain } =
    useEnvironmentChoice({ repo, temporary, reread, onChange, onStatusChange, onSummaryChange });
  // The dialog keeps the globals it opened with: a reload after its save replaces `globals` while
  // it is still open.
  const [editing, setEditing] = useState<{
    config: EnvironmentConfig;
    globals: EnvironmentConfig;
  } | null>(null);
  const scope = temporary || repo;
  useLoadWhen(open, DeferredEnvironmentDialog);
  if (!scope) return null;
  const notice = (
    <ChoiceNotice
      error={error}
      gone={gone ? selected.name : null}
      onRetry={readAgain}
      onChoose={open ? undefined : onOpen}
    />
  );
  if (!open) return <div className="px-3 py-2 empty:hidden">{notice}</div>;
  const option = (id: string, title: string, children?: ReactNode) => (
    <label
      key={id || 'none'}
      className={`flex cursor-pointer items-start gap-3 rounded-lg border px-3 py-2.5 transition-colors ${
        selected.id === id
          ? 'border-accent bg-accent-subtle/40'
          : 'border-border hover:bg-surface-hover'
      }`}
    >
      <input
        type="radio"
        name={`${titleId}-environment`}
        value={id}
        checked={selected.id === id}
        disabled={!globals}
        onChange={() => setSelected(id ? { id, name: title } : NO_ENVIRONMENT)}
        className="mt-1"
      />
      <span className="min-w-0 flex-1">
        <span className="block text-sm font-medium text-foreground">{title}</span>
        {children}
      </span>
    </label>
  );
  const name = temporary ? t('temporaryWorkspace.name') : repo;
  return (
    <>
      <DialogFrame
        title={t('environment.title')}
        description={
          <>
            <span className="block truncate" title={name}>
              {name}
            </span>
            {temporary ? (
              <span className="mt-3 block">{t('environment.temporaryHint')}</span>
            ) : null}
          </>
        }
        closeLabel={t('environment.close')}
        onClose={onClose}
        initialFocus={temporary ? '[data-environment-done]' : 'input[type="radio"]:checked'}
        footer={
          <>
            {temporary ? (
              <button
                type="button"
                className="ui-button ui-button-ghost"
                disabled={!globals}
                onClick={() => globals && setEditing({ config: globals, globals })}
              >
                {t('environment.editGlobals')}
              </button>
            ) : (
              <>
                <button
                  type="button"
                  className="ui-button ui-button-ghost"
                  disabled={!globals}
                  onClick={() => globals && setEditing({ config: emptyEnvironment(repo), globals })}
                >
                  <span aria-hidden="true">+</span>
                  {t('environment.new')}
                </button>
                {env ? (
                  <button
                    type="button"
                    className="ui-button ui-button-ghost"
                    onClick={() => globals && setEditing({ config: env, globals })}
                  >
                    {t(env.can_edit === false ? 'environment.viewItem' : 'environment.editItem', {
                      name: env.name,
                    })}
                  </button>
                ) : null}
              </>
            )}
            <button
              type="button"
              data-environment-done
              onClick={onClose}
              className="ui-button ui-button-primary ml-auto"
            >
              {t('environment.done')}
            </button>
          </>
        }
      >
        <div className="space-y-4 text-sm">
          {notice}
          {!globals && !error ? <LoadingLine>{t('environment.loading')}</LoadingLine> : null}
          {temporary ? (
            globals ? (
              <EffectiveConfiguration globals={globals} />
            ) : null
          ) : (
            <fieldset className="space-y-2">
              <legend className="sr-only">{t('environment.choose')}</legend>
              {items.map((item) =>
                option(
                  item.id,
                  item.name,
                  <span className="mt-1 flex flex-wrap items-center gap-1.5 text-xs text-secondary">
                    {item.team ? <TeamBadge name={item.team.name} /> : null}
                    {item.is_default ? <Badge>{t('environment.default')}</Badge> : null}
                    {globals ? (
                      <TestBadge environment={item} globalRevision={globals.revision} />
                    ) : null}
                    <span>{variableCount(t, item.variables.length)}</span>
                    {item.setup_script ? <span>· {t('environment.installScript')}</span> : null}
                    {item.start_script ? <span>· {t('environment.startScript')}</span> : null}
                  </span>,
                ),
              )}
              {option('', t('environment.none'))}
            </fieldset>
          )}
          {!temporary && globals ? (
            <Disclosure
              row
              className="rounded-lg border border-border"
              summary={t('environment.details')}
              summaryClassName="font-medium"
              bodyClassName="border-t border-border p-3"
            >
              <EffectiveConfiguration globals={globals} environment={env} />
            </Disclosure>
          ) : null}
        </div>
      </DialogFrame>
      {editing ? (
        <DeferredEnvironmentDialog
          initial={editing.config}
          globals={editing.globals}
          onSaved={(next) => {
            if (next.repo !== null && !editing.config.id) created.current = next.id;
            readAgain();
          }}
          onClose={() => {
            setEditing(null);
            // A test run in the editor changes its result here.
            readAgain();
          }}
        />
      ) : null}
    </>
  );
}
