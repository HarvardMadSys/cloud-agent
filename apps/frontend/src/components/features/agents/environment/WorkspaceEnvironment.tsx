'use client';

import { About } from '@/components/ui/About';
import { Disclosure } from '@/components/ui/Disclosure';
import { Badge } from '@/components/ui/Badge';
import type { StatusTone } from '@/components/ui/StatusText';
import Link from 'next/link';
import { isTemporaryWorkspace, namedProjectId } from '@/lib/temporaryWorkspace';
import { pollWhileVisible } from '@/lib/visiblePolling';
import { useEffect, useRef, useState } from 'react';
import { useT } from '@/components/providers';
import { getAgentConfig } from '@/lib/api/agents';
import { getNamedProject, type NamedProjectApi } from '@/lib/api/projects';
import {
  getEnvironmentActionRun,
  getGlobalEnvironment,
  getWorkspaceEnvironment,
  listEnvironments,
  refreshWorkspaceRuntime,
  skipWorkspaceStart,
  retryWorkspaceEnvironment,
  startEnvironmentAction,
  stopEnvironmentAction,
} from '@/lib/api/environments';
import type {
  ActionRun,
  EnvironmentBinding,
  EnvironmentConfig,
  EnvironmentVariable,
} from '@/lib/api/environments';
import {
  failure,
  say,
  type Message,
  type TranslationKey,
  type Translator,
} from '@/lib/i18n/translate';
import { DeferredEnvironmentDialog } from './DeferredEnvironmentDialog';
import { DeferredProjectDialog } from '../projects/DeferredProjectDialog';
import { emptyEnvironment } from './emptyEnvironment';
import {
  ACTIVE_STATES,
  EnvironmentSteps,
  StateBadge,
  TeamBadge,
  usePhaseLabel,
} from './EnvironmentStatus';
import { ErrorText } from '@/components/ui/ErrorText';
import { useLoadWhen } from '@/lib/onDemand';
import { useAction } from '@/lib/useAction';
import { LoadingLine } from '@/components/ui/LoadingLine';
import { Callout } from '@/components/ui/Callout';
import { CodeBox } from '@/components/ui/CodeBox';

type Status = 'none' | 'pending' | 'preparing' | 'ready' | 'failed';
const STATUS: Record<Status, { key: TranslationKey; tone: StatusTone }> = {
  none: { key: 'environment.status.none', tone: 'neutral' },
  pending: { key: 'environment.status.pending', tone: 'neutral' },
  preparing: { key: 'environment.status.preparing', tone: 'info' },
  ready: { key: 'environment.status.ready', tone: 'success' },
  failed: { key: 'environment.status.failed', tone: 'error' },
};

function status(bound: EnvironmentBinding): Status {
  if (bound.steps.some((s) => s.state === 'failed')) return 'failed';
  if (bound.steps.some((s) => s.state === 'running')) return 'preparing';
  if (bound.steps.length) return 'ready';
  return bound.required ? 'pending' : 'none';
}

function VariableList({
  variables,
  sourceLabel,
}: {
  variables: EnvironmentVariable[];
  sourceLabel: (source: EnvironmentVariable['source']) => string;
}) {
  const t = useT();
  if (!variables.length)
    return <p className="text-xs text-secondary">{t('environment.noVariables')}</p>;
  return (
    <ul className="divide-y divide-border rounded-lg border border-border text-xs">
      {variables.map((v) => (
        <li key={v.name} className="flex flex-wrap items-center gap-x-3 gap-y-0.5 px-3 py-1.5">
          <code className="min-w-0 truncate text-foreground">{v.name}</code>
          <span className="min-w-0 flex-1 truncate font-mono text-secondary">
            {v.secret ? '••••••' : v.value}
          </span>
          {v.phase !== 'both' ? (
            <span className="text-secondary">
              {t(v.phase === 'setup' ? 'environment.setupOnly' : 'environment.runtimeOnly')}
            </span>
          ) : null}
          <span className="text-secondary">{sourceLabel(v.source)}</span>
        </li>
      ))}
    </ul>
  );
}

/**
 * The idempotency key of each action start whose answer has not arrived. Outside the panel, which
 * unmounts with its tab: a Run pressed again after coming back is the same request.
 */
const pendingStarts = new Map<string, string>();

const words = (t: Translator, message: Message | null) => message && say(t, message);

function bumpRunVersion(versions: Map<string, number>, actionId: string): void {
  versions.set(actionId, (versions.get(actionId) ?? 0) + 1);
}

function workspaceEditLabel(
  temporary: boolean,
  projectId: string | null,
  bound: EnvironmentBinding,
): TranslationKey {
  if (temporary) return 'environment.editGlobals';
  if (projectId) return 'projects.environmentAction';
  if (bound.environment_id && !bound.environment_archived) {
    return bound.team ? 'environment.openTeamSaved' : 'environment.editSaved';
  }
  return 'environment.createForRepository';
}

function WorkspaceEnvironmentDialogs({
  editing,
  editingProject,
  onSaved,
  onCloseEnvironment,
  onCloseProject,
}: {
  editing: { config: EnvironmentConfig; globals: EnvironmentConfig } | null;
  editingProject: { project: NamedProjectApi; repos: string[] } | null;
  onSaved: () => void;
  onCloseEnvironment: () => void;
  onCloseProject: () => void;
}) {
  return (
    <>
      {editing ? (
        <DeferredEnvironmentDialog
          initial={editing.config}
          globals={editing.globals}
          onSaved={onSaved}
          onClose={onCloseEnvironment}
        />
      ) : null}
      {editingProject ? (
        <DeferredProjectDialog
          project={editingProject.project}
          availableRepos={editingProject.repos}
          initialTab="environment"
          onEnvironmentSaved={onSaved}
          onClose={onCloseProject}
        />
      ) : null}
    </>
  );
}

export function WorkspaceEnvironment({
  jobId,
  repo,
  onTerminal,
  visible = true,
}: {
  jobId: string;
  repo: string;
  onTerminal: () => void;
  visible?: boolean;
}) {
  const t = useT();
  const phase = usePhaseLabel();
  const temporary = isTemporaryWorkspace(repo);
  const projectId = namedProjectId(repo);
  const [bound, setBound] = useState<EnvironmentBinding | null>(null);
  const {
    busy,
    error,
    run: perform,
    fail,
  } = useAction((cause) => say(t, failure(cause, 'common.failed')));
  // Lasts until the next read succeeds; an action's failure stays until the owner acts again.
  const [loadError, setLoadError] = useState<Message | null>(null);
  const [runs, setRuns] = useState<Record<string, ActionRun>>({});
  // Fences list and detail responses that began before a local start or a newer cross-tab run was
  // observed.
  const runIds = useRef(new Map<string, string>());
  const runVersions = useRef(new Map<string, number>());
  const listedOutputs = useRef(new Map<string, string>());
  const localStarts = useRef(new Set<string>());
  const heading = useRef<HTMLHeadingElement>(null);
  const [reload, setReload] = useState(0);
  const [skipArmed, setSkipArmed] = useState(false);
  const [editing, setEditing] = useState<{
    config: EnvironmentConfig;
    globals: EnvironmentConfig;
  } | null>(null);
  const [editingProject, setEditingProject] = useState<{
    project: NamedProjectApi;
    repos: string[];
  } | null>(null);
  useLoadWhen(visible, DeferredEnvironmentDialog);
  useEffect(() => {
    if (!visible) return;
    let active = true;
    const adoptRuns = async (
      listed: ActionRun[],
      signal: AbortSignal,
      observedVersions: Map<string, number>,
    ) => {
      const adopted: ActionRun[] = [];
      const finished: ActionRun[] = [];
      for (const run of listed) {
        const actionId = run.action_id;
        if (
          !actionId ||
          localStarts.current.has(actionId) ||
          (runVersions.current.get(actionId) ?? 0) !== (observedVersions.get(actionId) ?? 0)
        )
          continue;
        if (runIds.current.get(actionId) !== run.id) {
          runIds.current.set(actionId, run.id);
          bumpRunVersion(runVersions.current, actionId);
          adopted.push(run);
        }
        if (!ACTIVE_STATES.includes(run.state) && listedOutputs.current.get(actionId) !== run.id) {
          listedOutputs.current.set(actionId, run.id);
          finished.push(run);
        }
      }
      if (adopted.length)
        setRuns((previous) => {
          const next = { ...previous };
          for (const run of adopted) next[run.action_id!] = run;
          return next;
        });
      await Promise.all(
        finished.map((run) =>
          getEnvironmentActionRun(run.id, signal)
            .then((value) => {
              const actionId = run.action_id!;
              if (!active || signal.aborted || runIds.current.get(actionId) !== run.id) return;
              setRuns((previous) =>
                previous[actionId]?.id === run.id ? { ...previous, [actionId]: value } : previous,
              );
            })
            .catch(() => {
              // The state is already shown; only its output is missing.
              const actionId = run.action_id!;
              if (listedOutputs.current.get(actionId) === run.id)
                listedOutputs.current.delete(actionId);
            }),
        ),
      );
    };
    const stop = pollWhileVisible(async (signal) => {
      try {
        const observedVersions = new Map(runVersions.current);
        const value = await getWorkspaceEnvironment(jobId, signal);
        if (!active || signal.aborted) return 5000;
        setBound(value);
        setLoadError(null);
        await adoptRuns(value.action_runs ?? [], signal, observedVersions);
        const unsettled =
          ['pending', 'preparing'].includes(status(value)) ||
          value.action_runs?.some((run) => ACTIVE_STATES.includes(run.state));
        // Keep reconciling even after success: a container restart or another tab can invalidate
        // readiness.
        return unsettled ? 5000 : 30000;
      } catch (e) {
        if (active && !signal.aborted) setLoadError(failure(e, 'common.failed'));
        return 5000;
      }
    });
    return () => {
      active = false;
      stop();
    };
  }, [jobId, reload, visible]);
  useEffect(() => {
    if (!visible) return;
    const current = Object.entries(runs).filter(([, run]) => ACTIVE_STATES.includes(run.state));
    if (!current.length) return;
    return pollWhileVisible(async (signal) => {
      const updates = await Promise.all(
        current.map(async ([actionId, run]) => {
          try {
            return [actionId, run.id, await getEnvironmentActionRun(run.id, signal)] as const;
          } catch (e) {
            if (!signal.aborted && runIds.current.get(actionId) === run.id) fail(e);
            return [actionId, run.id, null] as const;
          }
        }),
      );
      if (!signal.aborted) {
        for (const [actionId, expectedId, value] of updates)
          if (
            value &&
            runIds.current.get(actionId) === expectedId &&
            !ACTIVE_STATES.includes(value.state)
          )
            listedOutputs.current.set(actionId, value.id);
        setRuns((previous) => {
          let next = previous;
          for (const [actionId, expectedId, value] of updates) {
            if (
              value &&
              runIds.current.get(actionId) === expectedId &&
              previous[actionId]?.id === expectedId
            ) {
              if (next === previous) next = { ...previous };
              next[actionId] = value;
            }
          }
          return next;
        });
      }
      return 1500;
    }, 1500);
  }, [runs, visible, fail]);
  // The saved environment, which may be newer than the version this workspace is fixed to; editing
  // it changes what new tasks get.
  const openEditor = () =>
    perform(async () => {
      if (temporary) {
        const globals = await getGlobalEnvironment();
        setEditing({ config: globals, globals });
        return;
      }
      if (projectId) {
        const [project, cfg] = await Promise.all([
          getNamedProject(projectId),
          getAgentConfig().catch(() => ({ repos: [] as string[] })),
        ]);
        setEditingProject({ project, repos: cfg.repos });
        return;
      }
      const result = await listEnvironments(repo);
      const saved = result.environments.find((e) => e.id === bound?.environment_id);
      setEditing({ config: saved ?? emptyEnvironment(repo), globals: result.globals });
    });
  const shownError = error ?? words(t, loadError);

  if (!bound) {
    return (
      <section className="p-4" aria-label={t('environment.workspaceTitle')}>
        {shownError ? (
          <ErrorText role="alert" className="text-sm">
            {shownError}
          </ErrorText>
        ) : (
          <LoadingLine>{t('environment.loading')}</LoadingLine>
        )}
      </section>
    );
  }
  const state = status(bound);
  const failed = bound.steps.find((s) => s.state === 'failed');
  const name = bound.environment_name ?? t('environment.none');
  const sourceLabel = (source: EnvironmentVariable['source']) =>
    source === 'global' ? t('environment.sourceGlobal') : (bound.environment_name ?? '');
  // Whether you may change a team's environment is known once it is opened.
  const editLabel = workspaceEditLabel(temporary, projectId, bound);
  return (
    <section className="space-y-5 p-4" aria-label={t('environment.workspaceTitle')}>
      <div className="space-y-3 rounded-lg border border-border p-3">
        <div className="flex items-start justify-between gap-3">
          <div className="min-w-0">
            <h2
              ref={heading}
              tabIndex={-1}
              className="truncate text-sm font-semibold text-foreground focus:outline-none"
            >
              {name}
            </h2>
            {bound.environment_id ? (
              <p className="mt-0.5 flex flex-wrap items-center gap-1.5 text-xs text-secondary">
                {t('environment.versionLabel', { revision: bound.revision ?? 0 })}
                {bound.team ? <TeamBadge name={bound.team.name} /> : null}
              </p>
            ) : null}
          </div>
          <Badge dot tone={STATUS[state].tone}>
            {t(STATUS[state].key)}
          </Badge>
        </div>
        {state === 'pending' ? (
          <p className="text-xs text-secondary">{t('environment.pendingHint')}</p>
        ) : null}
        <EnvironmentSteps steps={bound.steps} />
        {failed ? (
          <Callout tone="error" className="space-y-2">
            <ErrorText className="text-sm font-medium">
              {t('environment.failedStep', { phase: phase(failed.phase) })}
            </ErrorText>
            <div className="flex flex-wrap items-center gap-2">
              <button
                type="button"
                className="ui-button ui-button-secondary ui-button-held"
                aria-disabled={busy}
                onClick={() =>
                  void perform(async () => {
                    await retryWorkspaceEnvironment(jobId);
                    setReload((v) => v + 1);
                    // This button goes once preparation starts again.
                    heading.current?.focus();
                  })
                }
              >
                {t('environment.retryPreparation')}
              </button>
              {failed.phase === 'start' ? (
                <span className="inline-flex items-center gap-1">
                  <button
                    type="button"
                    className="ui-button ui-button-ghost ui-button-held"
                    aria-disabled={busy || skipArmed}
                    onClick={() =>
                      skipArmed ||
                      void perform(async () => {
                        await skipWorkspaceStart(jobId);
                        setSkipArmed(true);
                      })
                    }
                  >
                    {t('environment.skipStart')}
                  </button>
                  <About name={t('environment.skipStart')}>{t('environment.skipHint')}</About>
                </span>
              ) : null}
            </div>
            {skipArmed && failed.phase === 'start' ? (
              <p className="text-xs text-secondary">{t('environment.skipArmed')}</p>
            ) : null}
          </Callout>
        ) : null}
      </div>

      {bound.environment_archived ? (
        <p className="rounded-lg border border-border bg-surface-muted p-3 text-xs text-secondary">
          {t('environment.archived')}
        </p>
      ) : bound.has_new_version ? (
        <div className="space-y-2 rounded-lg border border-status-info/30 bg-status-info/5 p-3 text-xs">
          <p className="text-foreground">
            {t('environment.newVersionAvailable', { revision: bound.revision ?? 0 })}
          </p>
          <Link
            href={`/?repo=${encodeURIComponent(repo)}`}
            className="inline-block font-medium ui-link"
          >
            {t('environment.newWorkspace')}
          </Link>
        </div>
      ) : null}

      {bound.actions.length ? (
        <div className="space-y-2">
          <h3 className="text-sm font-semibold text-foreground">{t('environment.actions')}</h3>
          <ul className="divide-y divide-border rounded-lg border border-border">
            {bound.actions.map((action) => {
              const run = runs[action.id];
              const running = !!run && ACTIVE_STATES.includes(run.state);
              return (
                <li key={action.id} className="space-y-2 px-3 py-2">
                  <div className="flex flex-wrap items-center gap-2">
                    <span className="min-w-0 flex-1 truncate text-sm text-foreground">
                      {action.name}
                    </span>
                    {run ? <StateBadge state={run.state} /> : null}
                    {running ? (
                      <button
                        type="button"
                        className="ui-button ui-button-secondary ui-button-held"
                        aria-disabled={busy}
                        onClick={() =>
                          void perform(async () => {
                            const result = await stopEnvironmentAction(run.id);
                            if (runIds.current.get(action.id) !== run.id) return;
                            if (!ACTIVE_STATES.includes(result.state))
                              listedOutputs.current.set(action.id, result.id);
                            setRuns((value) =>
                              value[action.id]?.id === run.id
                                ? { ...value, [action.id]: result }
                                : value,
                            );
                          })
                        }
                      >
                        {t('environment.stop')}
                      </button>
                    ) : (
                      <button
                        type="button"
                        className="ui-button ui-button-secondary ui-button-held"
                        aria-disabled={busy}
                        onClick={() =>
                          void perform(async () => {
                            // The same key for a retry after a lost response, so the command is not
                            // started twice.
                            const pending = `${jobId}:${action.id}`;
                            const key = pendingStarts.get(pending) ?? crypto.randomUUID();
                            pendingStarts.set(pending, key);
                            localStarts.current.add(action.id);
                            bumpRunVersion(runVersions.current, action.id);
                            try {
                              const result = await startEnvironmentAction(jobId, action.id, key);
                              pendingStarts.delete(pending);
                              runIds.current.set(action.id, result.id);
                              bumpRunVersion(runVersions.current, action.id);
                              if (!ACTIVE_STATES.includes(result.state))
                                listedOutputs.current.set(action.id, result.id);
                              setRuns((value) => ({ ...value, [action.id]: result }));
                            } finally {
                              localStarts.current.delete(action.id);
                            }
                          })
                        }
                      >
                        {t('environment.run')}
                      </button>
                    )}
                    <button
                      type="button"
                      className="ui-button ui-button-ghost"
                      onClick={onTerminal}
                    >
                      {t('environment.openOutput')}
                    </button>
                  </div>
                  <code className="block truncate font-mono text-xs text-secondary">
                    {action.command}
                  </code>
                  {run?.output ? (
                    <CodeBox
                      label={t('environment.outputOf', { name: action.name })}
                      height="sm"
                      className="break-all"
                    >
                      {run.output}
                    </CodeBox>
                  ) : null}
                </li>
              );
            })}
          </ul>
        </div>
      ) : null}

      <Disclosure
        row
        className="rounded-lg border border-border"
        summary={t('environment.configuration')}
        summaryClassName="text-sm font-medium"
        bodyClassName="space-y-4 border-t border-border p-3"
      >
        <div className="space-y-2">
          {bound.runtime_variables ? (
            <h3 className="text-xs font-medium text-secondary">{t('environment.baseVariables')}</h3>
          ) : null}
          <VariableList variables={bound.variables} sourceLabel={sourceLabel} />
        </div>
        {bound.runtime_variables ? (
          <div className="space-y-2">
            <h3 className="text-xs font-medium text-secondary">
              {t('environment.runtimeVariables')}
            </h3>
            <VariableList variables={bound.runtime_variables} sourceLabel={sourceLabel} />
          </div>
        ) : null}
        {(
          [
            ['setup_script', 'environment.installScript'],
            ['start_script', 'environment.startScript'],
          ] as const
        ).map(([key, label]) =>
          bound[key] ? (
            <div key={key}>
              <p className="mb-1 text-xs text-secondary">{t(label)}</p>
              <CodeBox label={t(label)} height="sm">
                {bound[key]}
              </CodeBox>
            </div>
          ) : null,
        )}
        {bound.binding_id ? (
          <div className="flex items-center gap-1">
            <button
              type="button"
              className="ui-button ui-button-secondary ui-button-held"
              aria-disabled={busy}
              onClick={() =>
                void perform(async () => {
                  await refreshWorkspaceRuntime(jobId, bound.runtime_revision ?? 0);
                  setReload((v) => v + 1);
                })
              }
            >
              {t('environment.refreshRuntime')}
            </button>
            <About name={t('environment.refreshRuntime')}>{t('environment.runtimeHint')}</About>
          </div>
        ) : null}
      </Disclosure>

      {/* The editor gives focus back on closing to the control that had it on opening: this one
          keeps it while the editor loads. */}
      <button
        type="button"
        className="ui-button ui-button-secondary ui-button-held"
        aria-disabled={busy}
        onClick={() => void openEditor()}
      >
        {t(editLabel)}
      </button>
      {shownError ? (
        <ErrorText role="alert" className="text-sm">
          {shownError}
        </ErrorText>
      ) : null}
      <WorkspaceEnvironmentDialogs
        editing={editing}
        editingProject={editingProject}
        onSaved={() => setReload((v) => v + 1)}
        onCloseEnvironment={() => setEditing(null)}
        onCloseProject={() => setEditingProject(null)}
      />
    </section>
  );
}
