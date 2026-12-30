'use client';

import { useEffect, useId, useRef, useState, type ReactNode } from 'react';
import { useT } from '@/components/providers';
import { DialogFrame } from '@/components/ui/DialogFrame';
import { SegmentedControl } from '@/components/ui/SegmentedControl';
import {
  getEnvironmentHistory,
  getEnvironmentRun,
  saveEnvironment,
  saveGlobalVariables,
} from '@/lib/api/environments';
import type {
  EnvironmentConfig,
  EnvironmentRun,
  EnvironmentTeam,
  EnvironmentVersion,
  VariableEdit,
} from '@/lib/api/environments';
import { failure, say, type TranslationKey } from '@/lib/i18n/translate';
import { useAction } from '@/lib/useAction';
import { Refusal } from '@/lib/utils/errors';
import { testCurrentVersion, useNewestGlobals } from './testCurrentVersion';
import { ACTIVE_STATES } from './EnvironmentStatus';
import { keepTyped, savedForm, type EnvironmentForm } from './keepTyped';
import { useNewestVersion } from './useNewestVersion';
import { actionProblem, EnvironmentActions } from './EnvironmentActions';
import { useEnvironmentTestRun } from './useEnvironmentTestRun';
import { EnvironmentDialogFooter } from './EnvironmentDialogFooter';
import {
  EnvironmentFields,
  environmentHeading,
  withChoicesOffered,
} from './EnvironmentDialogHeader';
import { HistoryTab } from './HistoryTab';
import { scriptProblem, ScriptsTab, type ScriptSuggestion } from './ScriptsTab';
import { TestTab } from './TestTab';
import { VariablesTab, type ImportPreview } from './VariablesTab';
import type { EnvironmentRequest, Perform } from './environmentRequest';
import '@/lib/i18n/dictionaries/environmentEditor';
import '@/lib/i18n/dictionaries/environmentActions';

type Tab = 'variables' | 'scripts' | 'actions' | 'test' | 'history';
const TAB_LABELS: Record<Tab, TranslationKey> = {
  variables: 'environment.tab.variables',
  scripts: 'environment.tab.scripts',
  actions: 'environment.tab.actions',
  test: 'environment.tab.test',
  history: 'environment.tab.history',
};

/**
 * The versions of an environment, newest first, read once they are `shown`. The server answers with
 * the newest ones only: `older` reads the ones before those, and is null once there are none.
 */
function useEnvironmentHistory(
  id: string | null,
  global: boolean,
  shown: boolean,
  fail: (cause: unknown) => void,
) {
  const [history, setHistory] = useState<EnvironmentVersion[] | null>(null);
  const [complete, setComplete] = useState(false);
  useEffect(() => {
    if (!shown || history || !id) return;
    let active = true;
    void getEnvironmentHistory(id, global)
      .then((result) => {
        if (!active) return;
        setHistory(result.versions);
        setComplete(false);
      })
      .catch((cause) => {
        if (active) fail(cause);
      });
    return () => {
      active = false;
    };
  }, [shown, history, id, global, fail]);

  const oldest = history?.at(-1)?.revision ?? 1;
  async function older() {
    const { versions } = await getEnvironmentHistory(id!, global, oldest);
    setHistory((read) => read && [...read, ...versions]);
    setComplete(versions.length === 0);
  }
  return {
    history,
    // The first version is 1.
    older: complete || oldest <= 1 ? null : older,
    /** To be read again, as a new version was saved. */
    forget: () => setHistory(null),
  };
}

/**
 * Edit one environment, or the owner's global variables when `initial.repo` is null. A new
 * environment with an empty `repo` chooses from `repos`. A team environment you may not change
 * opens read-only: it can still be tested, and its history read.
 */
export function EnvironmentDialog({
  initial,
  globals: openedWith,
  repos = [],
  githubConnected = true,
  teams = [],
  snapshotsEnabled = false,
  onSaved,
  onClose,
}: {
  initial: EnvironmentConfig;
  globals: EnvironmentConfig;
  repos?: string[];
  /** Whether the owner can choose from GitHub's repositories at all. */
  githubConnected?: boolean;
  /** Teams a new environment may be created for: those you own or administer. */
  teams?: EnvironmentTeam[];
  /** Whether a passing test also saves the installation for new tasks. */
  snapshotsEnabled?: boolean;
  onSaved: (value: EnvironmentConfig) => void;
  onClose: () => void;
}) {
  const t = useT();
  const titleId = useId();
  const global = initial.repo === null;
  const [globals, setGlobals] = useNewestGlobals(openedWith);
  const [edited, setValue] = useState(initial);
  const value = withChoicesOffered(edited, initial, repos, teams);
  const [opened] = useState(() => savedForm(initial));
  const [variables, setVariables] = useState<VariableEdit[]>(opened.variables);
  // The form now, and as the request that is out was sent: what differs was typed meanwhile.
  const form = useRef(opened);
  const asked = useRef(form.current);
  const [tab, setTab] = useState<Tab>('variables');
  const {
    busy,
    error,
    run: send,
    fail,
  } = useAction<EnvironmentRequest>((cause) => say(t, failure(cause, 'common.failed')));
  const [saved, setSaved] = useState(false);
  const [dirty, setDirty] = useState(false);
  // While it asks whether to discard unsaved changes, with the link to follow once they are.
  const [closing, setClosing] = useState<{ go?: () => void } | null>(null);
  const [importing, setImporting] = useState(false);
  const [dotenv, setDotenv] = useState('');
  const [preview, setPreview] = useState<ImportPreview | null>(null);
  const [suggestions, setSuggestions] = useState<ScriptSuggestion[] | null>(null);
  const [restoring, setRestoring] = useState<number | null>(null);
  const [run, setRun] = useState<EnvironmentRun | null>(null);
  const [runVersion, setRunVersion] = useState<{ revision: number; global: number } | null>(
    initial.latest_test
      ? { revision: initial.latest_test.revision, global: initial.latest_test.global_revision }
      : null,
  );
  const { history, older, forget } = useEnvironmentHistory(
    value.id,
    global,
    tab === 'history',
    fail,
  );
  const { base, onNewest } = useNewestVersion(opened, form, (next) => {
    show(next);
    forget();
  });
  const isNew = !value.id;
  const team = global ? null : (value.team ?? null);
  const readOnly = !global && value.can_edit === false;
  const tabs: Tab[] = global
    ? ['variables', ...(value.id ? (['history'] as const) : [])]
    : ['variables', 'scripts', 'actions', 'test', ...(value.id ? (['history'] as const) : [])];
  const importToggle = useRef<HTMLButtonElement>(null);
  const testButton = useRef<HTMLButtonElement>(null);

  function requestClose(go?: () => void) {
    if (busy !== false) return;
    if (dirty) setClosing({ go });
    else onClose();
  }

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
  useEnvironmentTestRun(run, setRun, fail);

  function change(next: EnvironmentConfig) {
    form.current = { ...form.current, value: next };
    setValue(next);
    setDirty(true);
    setSaved(false);
  }
  function changeVariables(next: VariableEdit[]) {
    form.current = { ...form.current, variables: next };
    setVariables(next);
    setDirty(true);
    setSaved(false);
  }
  function show(next: EnvironmentForm) {
    form.current = next;
    setValue(next.value);
    setVariables(next.variables);
  }
  function adopt(next: EnvironmentConfig) {
    const fresh = savedForm(next);
    const typed = form.current !== asked.current;
    show(typed ? keepTyped(asked.current, form.current, fresh) : fresh);
    asked.current = fresh;
    base.current = fresh;
    setDirty(typed);
    setSaved(!typed);
    forget();
    onSaved(next);
  }
  async function save() {
    if (!global) {
      if (!value.name.trim()) throw new Refusal('environment.nameRequired');
      if (!value.repo) throw new Refusal('environment.repositoryRequired');
      const script = scriptProblem(t, value);
      if (script) {
        setTab('scripts');
        throw new Error(script);
      }
      const problem = actionProblem(value.actions);
      if (problem) {
        setTab('actions');
        throw new Error(t(problem.key, problem.vars));
      }
    }
    const result = await onNewest(
      global
        ? saveGlobalVariables(value.revision, variables)
        : saveEnvironment({ ...value, variables }),
    );
    adopt(result);
    return result;
  }
  // An unchanged environment is already the version a test or an import should use.
  const ensureSaved = async () => (dirty || !value.id ? save() : value);
  const perform: Perform = (action, request) =>
    send(() => {
      asked.current = form.current;
      setSaved(false);
      return action();
    }, request);
  const saveAndTest = () =>
    perform(async () => {
      const current = await ensureSaved();
      setTab('test');
      const { run: started, globals: used } = await onNewest(testCurrentVersion(current, globals));
      setRun(started);
      setGlobals(used);
      setRunVersion({ revision: current.revision, global: used.revision });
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
        value={value}
        busy={busy !== false}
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
        older={older}
        readOnly={readOnly}
        value={value}
        global={global}
        busy={busy}
        restoring={restoring}
        setRestoring={setRestoring}
        onNewest={onNewest}
        adopt={adopt}
        perform={perform}
        focusHistoryTab={() => document.getElementById(`${titleId}-tab-history`)?.focus()}
      />
    ),
  };

  return (
    <DialogFrame
      size="3xl"
      tall={tabs.length > 1}
      {...environmentHeading(t, value)}
      closeLabel={t('environment.close')}
      // It asks before it drops a change.
      closeOnScrim
      onClose={() => requestClose()}
      busy={busy !== false}
      initialFocus={
        isNew && !global ? '[data-environment-name]' : '[role="tab"][aria-selected="true"]'
      }
      toolbar={
        <div className="space-y-3 px-6 pb-3 empty:hidden">
          {global ? null : (
            <EnvironmentFields
              initial={initial}
              value={value}
              isNew={isNew}
              readOnly={readOnly}
              repos={repos}
              githubConnected={githubConnected}
              teams={teams}
              change={change}
              onLeave={(event, go) => {
                if (!dirty) return;
                event.preventDefault();
                requestClose(go);
              }}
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
            <SegmentedControl
              kind="tab"
              idPrefix={titleId}
              onePanel
              label={t('environment.tabs')}
              items={tabs.map((id) => ({ value: id, label: t(TAB_LABELS[id]) }))}
              value={tab}
              onChange={setTab}
            />
          ) : null}
        </div>
      }
      footer={
        <EnvironmentDialogFooter
          confirmingClose={closing !== null}
          onKeepEditing={() => setClosing(null)}
          onDiscard={() => {
            onClose();
            closing?.go?.();
          }}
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
      }
    >
      <div
        id={`${titleId}-panel`}
        role={tabs.length > 1 ? 'tabpanel' : undefined}
        aria-labelledby={tabs.length > 1 ? `${titleId}-tab-${tab}` : undefined}
        className="pt-2"
      >
        {/* Read-only disables every control but a test's own and those that show the history. */}
        <fieldset
          disabled={readOnly && !['test', 'history'].includes(tab)}
          className="m-0 min-w-0 border-0 p-0"
        >
          {tabPanels[tab]()}
        </fieldset>
      </div>
    </DialogFrame>
  );
}
