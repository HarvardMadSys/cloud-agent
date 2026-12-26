'use client';

import { useEffect, useId, useMemo, useState } from 'react';
import { useT } from '@/components/providers';
import { DialogFrame } from '@/components/ui/DialogFrame';
import { ErrorText } from '@/components/ui/ErrorText';
import { SegmentedControl } from '@/components/ui/SegmentedControl';
import type { EnvironmentConfig, GlobalEnvironment, VariableEdit } from '@/lib/api/environments';
import {
  createNamedProject,
  getNamedProjectEnvironment,
  saveNamedProjectEnvironment,
  updateNamedProject,
  type NamedProjectApi,
} from '@/lib/api/projects';
import { failure, say, type Translator } from '@/lib/i18n/translate';
import { useAction } from '@/lib/useAction';
import { actionProblem } from '../environment/EnvironmentActions';
import { scriptProblem } from '../environment/ScriptsTab';
import { variableEdits } from '../environment/VariableEditor';
import { ProjectEnvironmentTab, type ProjectEnvSubTab } from './ProjectEnvironmentTab';
import { ProjectRepositoriesTab } from './ProjectRepositoriesTab';
import {
  resolveProjectMounts,
  type ProjectRepoDraft,
  type ResolvedProjectMount,
} from './projectMounts';
import '@/lib/i18n/dictionaries/environmentEditor';
import '@/lib/i18n/dictionaries/environmentActions';

export type ProjectDialogTab = 'repositories' | 'environment';

function draftsFromProject(project: NamedProjectApi | null | undefined): ProjectRepoDraft[] {
  if (!project) return [];
  const defaults = resolveProjectMounts(project.repositories.map((item) => ({ repo: item.repo })));
  return project.repositories.map((item, idx) => ({
    repo: item.repo,
    customMount: item.mount_path !== defaults[idx]?.defaultMount ? item.mount_path : '',
  }));
}

async function persistProjectRepositories(
  currentProject: NamedProjectApi | null,
  name: string,
  resolved: ResolvedProjectMount[],
  t: Translator,
): Promise<NamedProjectApi> {
  const trimmed = name.trim();
  if (!trimmed) throw new Error(t('projects.nameRequired'));
  if (resolved.length === 0) throw new Error(t('projects.reposRequired'));
  if (resolved.some((item) => item.invalidMount)) throw new Error(t('projects.mountInvalid'));
  if (resolved.some((item) => item.duplicateMount)) throw new Error(t('projects.mountDuplicate'));
  const repositories = resolved.map((item) => ({
    repo: item.repo,
    ...(item.custom ? { mount_path: item.mountPath } : {}),
  }));
  if (currentProject) {
    return updateNamedProject(currentProject.id, {
      revision: currentProject.revision,
      name: trimmed,
      repositories,
    });
  }
  return createNamedProject({ name: trimmed, repositories });
}

function ProjectDialogFooter({
  tab,
  isEdit,
  savedId,
  canSaveRepos,
  canSaveEnv,
  busy,
  error,
  envSavedNotice,
  onClose,
  onSaveRepos,
  onSaveEnv,
}: {
  tab: ProjectDialogTab;
  isEdit: boolean;
  savedId: string | null;
  canSaveRepos: boolean;
  canSaveEnv: boolean;
  busy: boolean;
  error: string | null;
  envSavedNotice: boolean;
  onClose: () => void;
  onSaveRepos: () => void;
  onSaveEnv: () => void;
}) {
  const t = useT();
  const repoSaveKey = busy ? 'projects.saving' : isEdit ? 'projects.save' : 'projects.create';
  return (
    <div className="flex w-full flex-wrap items-center gap-2">
      {error ? (
        <ErrorText role="alert" className="min-w-0 flex-1 text-xs">
          {error}
        </ErrorText>
      ) : envSavedNotice && tab === 'environment' ? (
        <span role="status" className="min-w-0 flex-1 text-xs text-status-success">
          {t('projects.envSaved')}
        </span>
      ) : (
        <span className="flex-1" />
      )}
      <button
        type="button"
        disabled={busy}
        onClick={onClose}
        className="ui-button ui-button-secondary"
      >
        {t('projects.cancel')}
      </button>
      {tab === 'repositories' ? (
        <button
          type="button"
          disabled={!canSaveRepos}
          aria-disabled={busy}
          aria-busy={busy}
          onClick={onSaveRepos}
          className="ui-button ui-button-primary ui-button-held"
        >
          {t(repoSaveKey)}
        </button>
      ) : savedId ? (
        <button
          type="button"
          disabled={!canSaveEnv}
          aria-disabled={busy}
          aria-busy={busy}
          onClick={onSaveEnv}
          className="ui-button ui-button-primary ui-button-held"
        >
          {t(busy ? 'projects.saving' : 'projects.saveEnvironment')}
        </button>
      ) : null}
    </div>
  );
}

export function ProjectDialog({
  project,
  availableRepos,
  initialTab = 'repositories',
  onClose,
  onSaved,
  onEnvironmentSaved,
}: {
  /** Existing project to edit, or null/undefined to create a new multi-repo project. */
  project?: NamedProjectApi | null;
  availableRepos: string[];
  initialTab?: ProjectDialogTab;
  onClose: () => void;
  onSaved?: (saved: NamedProjectApi) => void;
  onEnvironmentSaved?: (environment: EnvironmentConfig, globals: GlobalEnvironment) => void;
}) {
  const t = useT();
  const tabId = useId();
  const [currentProject, setCurrentProject] = useState<NamedProjectApi | null>(project ?? null);
  const [tab, setTab] = useState<ProjectDialogTab>(project ? initialTab : 'repositories');
  const [name, setName] = useState(() => project?.name ?? '');
  const [entries, setEntries] = useState<ProjectRepoDraft[]>(() => draftsFromProject(project));
  const [envLoading, setEnvLoading] = useState(false);
  const [envLoadedFor, setEnvLoadedFor] = useState<string | null>(null);
  const [envValue, setEnvValue] = useState<EnvironmentConfig | null>(null);
  const [envVariables, setEnvVariables] = useState<VariableEdit[]>([]);
  const [envGlobals, setEnvGlobals] = useState<GlobalEnvironment | null>(null);
  const [envSubTab, setEnvSubTab] = useState<ProjectEnvSubTab>('variables');
  const [envSavedNotice, setEnvSavedNotice] = useState(false);

  const { busy, error, run, fail, clear } = useAction((cause) =>
    say(t, failure(cause, 'common.failed')),
  );

  const savedId = currentProject?.id ?? null;
  const resolved = useMemo(() => resolveProjectMounts(entries), [entries]);

  useEffect(() => {
    if (tab !== 'environment' || !savedId || envLoadedFor === savedId) return undefined;
    const controller = new AbortController();
    setEnvLoading(true);
    getNamedProjectEnvironment(savedId, controller.signal)
      .then((res) => {
        if (controller.signal.aborted) return;
        setEnvValue(res.environment);
        setEnvVariables(variableEdits(res.environment.variables));
        setEnvGlobals(res.globals);
        setEnvLoadedFor(savedId);
        setEnvLoading(false);
      })
      .catch((cause: unknown) => {
        if (controller.signal.aborted) return;
        setEnvLoading(false);
        fail(cause);
      });
    return () => controller.abort();
  }, [tab, savedId, envLoadedFor, fail]);

  function toggleRepo(repo: string) {
    clear();
    setEntries((prev) => {
      const exists = prev.some((item) => item.repo.toLowerCase() === repo.toLowerCase());
      return exists
        ? prev.filter((item) => item.repo.toLowerCase() !== repo.toLowerCase())
        : [...prev, { repo, customMount: '' }];
    });
  }

  function updateCustomMount(repo: string, customMount: string) {
    clear();
    setEntries((prev) =>
      prev.map((item) =>
        item.repo.toLowerCase() === repo.toLowerCase() ? { ...item, customMount } : item,
      ),
    );
  }

  async function saveRepositories() {
    const saved = await persistProjectRepositories(currentProject, name, resolved, t);
    setCurrentProject(saved);
    onSaved?.(saved);
    onClose();
  }

  async function saveEnvironment() {
    if (!savedId || !envValue) return;
    const scriptErr = scriptProblem(t, envValue);
    if (scriptErr) {
      setEnvSubTab('scripts');
      throw new Error(scriptErr);
    }
    const actionErr = actionProblem(envValue.actions);
    if (actionErr) {
      setEnvSubTab('actions');
      throw new Error(t(actionErr.key, actionErr.vars));
    }
    const res = await saveNamedProjectEnvironment(savedId, {
      revision: envValue.revision,
      setup_script: envValue.setup_script,
      start_script: envValue.start_script,
      verify_script: envValue.verify_script,
      update_script: envValue.update_script,
      actions: envValue.actions,
      variables: envVariables,
    });
    setEnvValue(res.environment);
    setEnvVariables(variableEdits(res.environment.variables));
    setEnvGlobals(res.globals);
    setEnvSavedNotice(true);
    onEnvironmentSaved?.(res.environment, res.globals);
  }

  const canSaveRepos =
    name.trim().length > 0 &&
    resolved.length > 0 &&
    !resolved.some((item) => item.invalidMount || item.duplicateMount);

  return (
    <DialogFrame
      size="2xl"
      tall
      title={t(currentProject ? 'projects.editTitle' : 'projects.createTitle')}
      description={currentProject?.name}
      closeLabel={t('projects.close')}
      onClose={() => {
        if (!busy) onClose();
      }}
      busy={busy}
      initialFocus={currentProject ? '[role="tab"][aria-selected="true"]' : '[data-project-name]'}
      toolbar={
        <div className="px-6 pb-3">
          <SegmentedControl
            kind="tab"
            idPrefix={tabId}
            onePanel
            label={t('projects.tabs')}
            items={[
              { value: 'repositories', label: t('projects.tab.repositories') },
              { value: 'environment', label: t('projects.tab.environment') },
            ]}
            value={tab}
            onChange={(next) => {
              clear();
              setEnvSavedNotice(false);
              setTab(next);
            }}
          />
        </div>
      }
      footer={
        <ProjectDialogFooter
          tab={tab}
          isEdit={Boolean(currentProject)}
          savedId={savedId}
          canSaveRepos={canSaveRepos}
          canSaveEnv={Boolean(envValue && !envLoading)}
          busy={busy}
          error={error}
          envSavedNotice={envSavedNotice}
          onClose={onClose}
          onSaveRepos={() => void run(saveRepositories)}
          onSaveEnv={() => {
            setEnvSavedNotice(false);
            void run(saveEnvironment);
          }}
        />
      }
    >
      <div
        id={`${tabId}-panel`}
        role="tabpanel"
        aria-labelledby={`${tabId}-tab-${tab}`}
        className="pt-1"
      >
        {tab === 'repositories' ? (
          <ProjectRepositoriesTab
            name={name}
            onNameChange={(next) => {
              clear();
              setName(next);
            }}
            availableRepos={availableRepos}
            entries={entries}
            resolved={resolved}
            isEdit={Boolean(currentProject)}
            busy={busy}
            onToggleRepo={toggleRepo}
            onCustomMountChange={updateCustomMount}
          />
        ) : (
          <ProjectEnvironmentTab
            savedProjectId={savedId}
            loading={envLoading}
            value={envValue}
            variables={envVariables}
            inheritedGlobals={envGlobals?.variables ?? []}
            busy={busy}
            subTab={envSubTab}
            onSubTabChange={setEnvSubTab}
            onChangeValue={(next) => {
              setEnvSavedNotice(false);
              setEnvValue(next);
            }}
            onChangeVariables={(next) => {
              setEnvSavedNotice(false);
              setEnvVariables(next);
            }}
          />
        )}
      </div>
    </DialogFrame>
  );
}
