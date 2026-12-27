'use client';

import '@/lib/i18n/dictionaries/projects';

import { useEffect, useId, useMemo, useState, type RefObject } from 'react';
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
  defaultProjectName,
  MAX_REPOS_PER_PROJECT,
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

function canSubmitProjectRepos({
  currentProject,
  name,
  resolved,
  hasSingleRepoHandler,
}: {
  currentProject: NamedProjectApi | null;
  name: string;
  resolved: ResolvedProjectMount[];
  hasSingleRepoHandler: boolean;
}): boolean {
  if (resolved.length === 0) return false;
  if (!currentProject && resolved.length === 1 && hasSingleRepoHandler) return true;
  if (currentProject && name.trim().length === 0) return false;
  return !resolved.some((item) => item.invalidMount || item.duplicateMount);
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
  existingProjectNames = [],
  existingSingleRepos = [],
  addedRepo,
  onConsumedAddedRepo,
  reposLoading = false,
  reposError = null,
  onRetryRepos,
  githubConnected = true,
  showManageLink = false,
  onCreateRepository,
  initialTab = 'repositories',
  returnFocus,
  onClose,
  onSelectSingleRepo,
  onSaved,
  onEnvironmentSaved,
}: {
  /** Existing project to edit, or null/undefined to create a new project. */
  project?: NamedProjectApi | null;
  availableRepos: string[];
  existingProjectNames?: readonly string[];
  existingSingleRepos?: readonly string[];
  addedRepo?: string | null;
  onConsumedAddedRepo?: () => void;
  reposLoading?: boolean;
  reposError?: string | null;
  onRetryRepos?: () => void;
  githubConnected?: boolean;
  showManageLink?: boolean;
  onCreateRepository?: () => void;
  initialTab?: ProjectDialogTab;
  returnFocus?: RefObject<HTMLElement>;
  onClose: () => void;
  onSelectSingleRepo?: (repo: string) => void;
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
  const isEdit = Boolean(currentProject);
  const resolved = useMemo(() => resolveProjectMounts(entries), [entries]);
  const suggestedName = useMemo(
    () => defaultProjectName(resolved, existingProjectNames),
    [resolved, existingProjectNames],
  );

  useEffect(() => {
    if (!addedRepo) return;
    setEntries((prev) => {
      if (prev.length >= MAX_REPOS_PER_PROJECT) return prev;
      if (prev.some((item) => item.repo.toLowerCase() === addedRepo.toLowerCase())) return prev;
      return [...prev, { repo: addedRepo, customMount: '' }];
    });
    onConsumedAddedRepo?.();
  }, [addedRepo, onConsumedAddedRepo]);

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

  function addRepo(repo: string) {
    clear();
    setEntries((prev) => {
      if (prev.length >= MAX_REPOS_PER_PROJECT) return prev;
      if (prev.some((item) => item.repo.toLowerCase() === repo.toLowerCase())) return prev;
      return [...prev, { repo, customMount: '' }];
    });
  }

  function removeRepo(repo: string) {
    clear();
    setEntries((prev) => prev.filter((item) => item.repo.toLowerCase() !== repo.toLowerCase()));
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
    if (!currentProject && resolved.length === 1 && onSelectSingleRepo) {
      onSelectSingleRepo(resolved[0].repo);
      onClose();
      return;
    }
    const effectiveName = currentProject ? name : name.trim() || suggestedName;
    const saved = await persistProjectRepositories(currentProject, effectiveName, resolved, t);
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

  const canSaveRepos = canSubmitProjectRepos({
    currentProject,
    name,
    resolved,
    hasSingleRepoHandler: Boolean(onSelectSingleRepo),
  });

  const body =
    tab === 'repositories' ? (
      <ProjectRepositoriesTab
        name={name}
        onNameChange={(next) => {
          clear();
          setName(next);
        }}
        suggestedName={suggestedName}
        availableRepos={availableRepos}
        existingSingleRepos={existingSingleRepos}
        entries={entries}
        resolved={resolved}
        isEdit={isEdit}
        busy={busy}
        reposLoading={reposLoading}
        reposError={reposError}
        onRetryRepos={onRetryRepos}
        githubConnected={githubConnected}
        showManageLink={showManageLink}
        onCreateRepository={onCreateRepository}
        onCloseDialog={onClose}
        onAddRepo={addRepo}
        onRemoveRepo={removeRepo}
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
    );

  return (
    <DialogFrame
      size={isEdit ? '2xl' : 'lg'}
      tall={isEdit}
      title={t(isEdit ? 'projects.editTitle' : 'projects.createTitle')}
      description={currentProject?.name}
      closeLabel={t('projects.close')}
      onClose={() => {
        if (!busy) onClose();
      }}
      busy={busy}
      returnFocus={returnFocus}
      initialFocus={isEdit ? '[role="tab"][aria-selected="true"]' : undefined}
      toolbar={
        isEdit ? (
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
        ) : undefined
      }
      footer={
        <ProjectDialogFooter
          tab={tab}
          isEdit={isEdit}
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
      {isEdit ? (
        <div
          id={`${tabId}-panel`}
          role="tabpanel"
          aria-labelledby={`${tabId}-tab-${tab}`}
          className="pt-1"
        >
          {body}
        </div>
      ) : (
        <div className="pt-1">{body}</div>
      )}
    </DialogFrame>
  );
}
