'use client';

import { useEffect, useId, useRef, useState, type ReactNode } from 'react';
import { createPortal } from 'react-dom';
import { useT } from '@/components/providers';
import { useModalDialog } from '@/components/ui/useModalDialog';
import {
  getEnvironmentHistory,
  getEnvironmentRun,
  saveEnvironment,
  saveGlobalVariables,
  testEnvironment,
} from '@/lib/api/environments';
import type {
  EnvironmentConfig,
  EnvironmentRun,
  EnvironmentTeam,
  VariableEdit,
} from '@/lib/api/environments';
import { failure, type Message, type TranslationKey } from '@/lib/i18n/translate';
import { ACTIVE_STATES } from './EnvironmentStatus';
import { variableEdits } from './VariableEditor';
import { actionProblem, EnvironmentActions } from './EnvironmentActions';
import { useEnvironmentTestRun } from './useEnvironmentTestRun';
import { EnvironmentDialogFooter } from './EnvironmentDialogFooter';
import { EnvironmentDialogTitle, EnvironmentFields } from './EnvironmentDialogHeader';
import { HistoryTab } from './HistoryTab';
import { ScriptsTab, type ScriptSuggestion } from './ScriptsTab';
import { TestTab } from './TestTab';
import { VariablesTab, type ImportPreview } from './VariablesTab';
import { ExitGhost } from '@/lib/exitGhost';

// The one place an environment is edited. Settings, the new-task picker and a
// conversation's Environment panel all open this dialog rather than each
// embedding their own editor, so the same environment looks and saves the
// same way wherever it is changed.

type Tab = 'variables' | 'scripts' | 'actions' | 'test' | 'history';
const TAB_LABELS: Record<Tab, TranslationKey> = {
  variables: 'environment.tab.variables',
  scripts: 'environment.tab.scripts',
  actions: 'environment.tab.actions',
  test: 'environment.tab.test',
  history: 'environment.tab.history',
};

/**
 * Edit one environment, or the owner's global variables when `initial.repo`
 * is null. A new environment whose repository is still to be chosen has an
 * empty `repo` and is given `repos` to choose from, and is created for one of
 * `teams` when one is chosen. A team environment you may not change opens
 * read-only: it can still be tested, and its history read.
 */
export function EnvironmentDialog({
  initial,
  globals,
  repos = [],
  teams = [],
  snapshotsEnabled = false,
  onSaved,
  onClose,
}: {
  initial: EnvironmentConfig;
  globals: EnvironmentConfig;
  repos?: string[];
  /** Teams a new environment may be created for: those you own or administer. */
  teams?: EnvironmentTeam[];
  /** Whether a passing test also saves the installation for new tasks. */
  snapshotsEnabled?: boolean;
  onSaved: (value: EnvironmentConfig) => void;
  onClose: () => void;
}) {
  const t = useT();
  const titleId = useId();
  const panel = useRef<HTMLDivElement>(null);
  const global = initial.repo === null;
  const [value, setValue] = useState(initial);
  const [variables, setVariables] = useState<VariableEdit[]>(() =>
    variableEdits(initial.variables),
  );
  const [tab, setTab] = useState<Tab>('variables');
  const [busy, setBusy] = useState(false);
  // Said as it is shown: the effects that set it need no `t`.
  const [error, setError] = useState<Message | null>(null);
  const [saved, setSaved] = useState(false);
  const [dirty, setDirty] = useState(false);
  const [confirmingClose, setConfirmingClose] = useState(false);
  const [importing, setImporting] = useState(false);
  const [dotenv, setDotenv] = useState('');
  const [preview, setPreview] = useState<ImportPreview[] | null>(null);
  const [suggestions, setSuggestions] = useState<ScriptSuggestion[] | null>(null);
  const [history, setHistory] = useState<EnvironmentConfig[] | null>(null);
  const [restoring, setRestoring] = useState<number | null>(null);
  const [run, setRun] = useState<EnvironmentRun | null>(null);
  const [runVersion, setRunVersion] = useState<{ revision: number; global: number } | null>(
    initial.latest_test
      ? { revision: initial.latest_test.revision, global: initial.latest_test.global_revision }
      : null,
  );
  const isNew = !value.id;
  const team = global ? null : (value.team ?? null);
  const readOnly = !global && value.can_edit === false;
  const tabs: Tab[] = global
    ? ['variables', ...(value.id ? (['history'] as const) : [])]
    : ['variables', 'scripts', 'actions', 'test', ...(value.id ? (['history'] as const) : [])];
  const tabButtons = useRef<Partial<Record<Tab, HTMLButtonElement | null>>>({});
  const importToggle = useRef<HTMLButtonElement>(null);
  const testButton = useRef<HTMLButtonElement>(null);

  function requestClose() {
    if (busy) return;
    if (dirty) setConfirmingClose(true);
    else onClose();
  }
  useModalDialog(panel, {
    busy,
    onClose: requestClose,
    initialFocus:
      isNew && !global ? '[data-environment-name]' : '[role="tab"][aria-selected="true"]',
  });

  // The last test of the saved version, shown when the Test tab first opens.
  useEffect(() => {
    if (tab !== 'test' || run || !initial.latest_test) return;
    let active = true;
    void getEnvironmentRun(initial.latest_test.id)
      .then((result) => {
        if (active) setRun(result);
      })
      .catch(() => {});
    return () => {
      active = false;
    };
  }, [tab, run, initial.latest_test]);
  useEffect(() => {
    if (tab !== 'history' || history || !value.id) return;
    let active = true;
    void getEnvironmentHistory(value.id, global)
      .then((result) => {
        if (active) setHistory(result.versions);
      })
      .catch((cause) => {
        if (active) setError(failure(cause, 'common.failed'));
      });
    return () => {
      active = false;
    };
  }, [tab, history, value.id, global]);
  useEnvironmentTestRun(run, setRun, setError);

  function change(next: EnvironmentConfig) {
    setValue(next);
    setDirty(true);
    setSaved(false);
  }
  function changeVariables(next: VariableEdit[]) {
    setVariables(next);
    setDirty(true);
    setSaved(false);
  }
  function adopt(next: EnvironmentConfig) {
    setValue(next);
    setVariables(variableEdits(next.variables));
    setDirty(false);
    setSaved(true);
    setHistory(null);
    onSaved(next);
  }
  async function save() {
    if (!global) {
      if (!value.name.trim()) throw new Error(t('environment.nameRequired'));
      if (!value.repo) throw new Error(t('environment.repositoryRequired'));
      const problem = actionProblem(value.actions);
      if (problem) {
        setTab('actions');
        throw new Error(t(problem.key, problem.vars));
      }
    }
    const result = global
      ? await saveGlobalVariables(value.revision, variables)
      : await saveEnvironment({ ...value, variables });
    adopt(result);
    return result;
  }
  // Saves only what has not been saved: an unchanged environment is already
  // the version a test or an import should use.
  const ensureSaved = async () => (dirty || !value.id ? save() : value);
  // While one request is out, the controls that send another are marked
  // aria-disabled, not disabled, and a press does nothing: a browser takes
  // focus from a disabled control, and a keyboard user would lose their place.
  async function perform(action: () => Promise<unknown>) {
    if (busy) return;
    setBusy(true);
    setError(null);
    setSaved(false);
    try {
      await action();
    } catch (cause) {
      setError(failure(cause, 'common.failed'));
    } finally {
      setBusy(false);
    }
  }
  const saveAndTest = () =>
    perform(async () => {
      const current = await ensureSaved();
      setTab('test');
      setRun(await testEnvironment(current.id!, current.revision, globals.revision));
      setRunVersion({ revision: current.revision, global: globals.revision });
    });
  const testing = !!run && ACTIVE_STATES.includes(run.state);

  const tabPanels: Record<Tab, () => ReactNode> = {
    variables: () => (
      <VariablesTab
        value={value}
        globals={globals}
        global={global}
        team={team}
        variables={variables}
        changeVariables={changeVariables}
        busy={busy}
        importToggle={importToggle}
        importing={importing}
        setImporting={setImporting}
        dotenv={dotenv}
        setDotenv={setDotenv}
        preview={preview}
        setPreview={setPreview}
        save={save}
        ensureSaved={ensureSaved}
        adopt={adopt}
        perform={perform}
      />
    ),
    scripts: () => (
      <ScriptsTab
        titleId={titleId}
        value={value}
        busy={busy}
        suggestions={suggestions}
        setSuggestions={setSuggestions}
        change={change}
        perform={perform}
      />
    ),
    actions: () => (
      <EnvironmentActions
        actions={value.actions}
        onChange={(actions) => change({ ...value, actions })}
      />
    ),
    test: () => (
      <TestTab
        run={run}
        runVersion={runVersion}
        testing={testing}
        dirty={dirty}
        value={value}
        globals={globals}
        snapshotsEnabled={snapshotsEnabled}
        testButton={testButton}
        setRun={setRun}
        perform={perform}
      />
    ),
    history: () => (
      <HistoryTab
        history={history}
        value={value}
        global={global}
        busy={busy}
        restoring={restoring}
        setRestoring={setRestoring}
        adopt={adopt}
        perform={perform}
        focusHistoryTab={() => tabButtons.current.history?.focus()}
      />
    ),
  };

  if (typeof document === 'undefined') return null;
  return createPortal(
    <div className="fixed inset-0 z-[70] flex items-center justify-center p-4">
      <button
        type="button"
        tabIndex={-1}
        aria-label={t('environment.close')}
        onClick={requestClose}
        className="ui-scrim absolute inset-0 cursor-default bg-gray-900/25 backdrop-blur-[2px] dark:bg-black/50"
      />
      <div
        ref={panel}
        role="dialog"
        aria-modal="true"
        aria-labelledby={titleId}
        className={`ui-dialog-panel relative flex max-h-full w-full max-w-3xl flex-col overflow-hidden rounded-2xl border border-border bg-surface shadow-card ${
          // A fixed height, so moving between sections does not resize the dialog.
          tabs.length > 1 ? 'h-[min(46rem,100%)]' : ''
        }`}
      >
        <div className="shrink-0 space-y-3 px-6 pb-3 pt-5">
          <EnvironmentDialogTitle
            titleId={titleId}
            value={value}
            global={global}
            isNew={isNew}
            busy={busy}
            requestClose={requestClose}
          />
          {global ? null : (
            <EnvironmentFields
              initial={initial}
              value={value}
              isNew={isNew}
              readOnly={readOnly}
              repos={repos}
              teams={teams}
              change={change}
            />
          )}
          {team ? (
            <p className="rounded-lg bg-surface-muted px-3 py-2 text-xs leading-5 text-secondary">
              {t(
                readOnly
                  ? 'environment.teamReadOnly'
                  : isNew
                    ? 'environment.teamNew'
                    : 'environment.teamShared',
                { team: team.name },
              )}
            </p>
          ) : null}
          {tabs.length > 1 ? (
            <div
              role="tablist"
              aria-label={t('environment.tabs')}
              className="flex gap-1 overflow-x-auto rounded-lg border border-border bg-surface-muted p-1"
            >
              {tabs.map((id, index) => (
                <button
                  key={id}
                  ref={(element) => {
                    tabButtons.current[id] = element;
                  }}
                  type="button"
                  role="tab"
                  id={`${titleId}-tab-${id}`}
                  aria-controls={`${titleId}-panel`}
                  aria-selected={tab === id}
                  tabIndex={tab === id ? 0 : -1}
                  onClick={() => setTab(id)}
                  onKeyDown={(event) => {
                    const next: Partial<Record<string, number>> = {
                      ArrowRight: (index + 1) % tabs.length,
                      ArrowLeft: (index - 1 + tabs.length) % tabs.length,
                      Home: 0,
                      End: tabs.length - 1,
                    };
                    const target = next[event.key];
                    if (target === undefined) return;
                    event.preventDefault();
                    setTab(tabs[target]);
                    tabButtons.current[tabs[target]]?.focus();
                  }}
                  className={`ui-focus-ring min-h-8 shrink-0 rounded-md px-3 text-sm font-medium transition-colors [@media(pointer:coarse)]:min-h-11 ${
                    tab === id
                      ? 'bg-surface text-foreground shadow-subtle'
                      : 'text-secondary hover:bg-surface-hover hover:text-foreground'
                  }`}
                >
                  {t(TAB_LABELS[id])}
                </button>
              ))}
            </div>
          ) : null}
        </div>
        <div
          id={`${titleId}-panel`}
          role={tabs.length > 1 ? 'tabpanel' : undefined}
          aria-labelledby={tabs.length > 1 ? `${titleId}-tab-${tab}` : undefined}
          className="min-h-0 flex-1 overflow-y-auto px-6 pb-5 pt-2"
        >
          {/* Read-only disables every control but a test's own. */}
          <fieldset disabled={readOnly && tab !== 'test'} className="m-0 min-w-0 border-0 p-0">
            {tabPanels[tab]()}
          </fieldset>
        </div>
        <EnvironmentDialogFooter
          confirmingClose={confirmingClose}
          setConfirmingClose={setConfirmingClose}
          onClose={onClose}
          error={error}
          dirty={dirty}
          saved={saved}
          global={global}
          isNew={isNew}
          readOnly={readOnly}
          busy={busy}
          testing={testing}
          testButton={testButton}
          saveAndTest={saveAndTest}
          save={save}
          perform={perform}
        />
      </div>
      <ExitGhost />
    </div>,
    document.body,
  );
}
