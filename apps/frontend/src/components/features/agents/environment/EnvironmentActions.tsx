'use client';

import { useT } from '@/components/providers';
import { CloseIcon } from '@/components/ui/DialogCloseButton';
import type { EnvironmentAction } from '@/lib/api/environments';
import type { TranslationKey, TranslationVars } from '@/lib/i18n/translate';

// What the service accepts for an action (`EnvironmentAction` and
// `EnvironmentScripts` in `cloud_agent_shared/environment.py`). Checked here
// first: the service names a refused action by its place in a list, in
// English, such as "actions 3 name: String should have at least 1 character".
const MAX_ACTIONS = 20;
const MAX_NAME = 80;
const MAX_COMMAND = 8000;
const MAX_DIRECTORY = 4096;

export function ArrowIcon({ up }: { up: boolean }) {
  return (
    <svg
      aria-hidden="true"
      viewBox="0 0 20 20"
      className="h-4 w-4"
      fill="none"
      stroke="currentColor"
      strokeWidth={1.6}
    >
      <path
        strokeLinecap="round"
        strokeLinejoin="round"
        d={up ? 'm6 12 4-4 4 4' : 'm6 8 4 4 4-4'}
      />
    </svg>
  );
}

/** A directory the service refuses: outside the workspace, or not a path at all. */
function leavesWorkspace(directory: string): boolean {
  return (
    directory.startsWith('/') || directory.split('/').includes('..') || directory.includes('\0')
  );
}

/**
 * What the first action the service would refuse lacks, or null when every one is whole.
 * Names must differ, as the service compares them (trimmed, in any case): a
 * task's Environment panel shows each action by its name alone.
 */
export function actionProblem(
  actions: EnvironmentAction[],
): { key: TranslationKey; vars: TranslationVars } | null {
  const numbers = new Map<string, number>();
  for (const [index, action] of actions.entries()) {
    const vars = { number: index + 1 };
    const name = action.name.trim().toLowerCase();
    if (!name) return { key: 'environment.actionNameRequired', vars };
    const first = numbers.get(name);
    if (first) return { key: 'environment.actionNameTaken', vars: { ...vars, first } };
    numbers.set(name, index + 1);
    if (!action.command.trim()) return { key: 'environment.actionCommandRequired', vars };
    if (leavesWorkspace(action.cwd)) return { key: 'environment.actionDirectoryInvalid', vars };
  }
  return null;
}

/** The Actions tab of the environment dialog: named commands a task can run with one click. */
export function EnvironmentActions({
  actions,
  onChange,
}: {
  actions: EnvironmentAction[];
  onChange: (actions: EnvironmentAction[]) => void;
}) {
  const t = useT();
  const edit = (index: number, change: Partial<EnvironmentAction>) =>
    onChange(actions.map((action, i) => (i === index ? { ...action, ...change } : action)));
  function move(index: number, by: number) {
    const next = [...actions];
    [next[index], next[index + by]] = [next[index + by], next[index]];
    onChange(next);
  }
  const full = actions.length >= MAX_ACTIONS;
  return (
    <div className="space-y-3">
      <p className="text-sm text-secondary">{t('environment.actionsHelp')}</p>
      {actions.length === 0 ? (
        <p className="rounded-lg border border-dashed border-border px-4 py-6 text-center text-sm text-secondary">
          {t('environment.noActions')}
        </p>
      ) : (
        <ol className="space-y-2">
          {actions.map((action, index) => (
            <li key={action.id} className="space-y-2 rounded-lg border border-border p-3">
              <div className="flex items-center gap-2">
                <input
                  aria-label={t('environment.actionName')}
                  className="ui-input min-w-0 flex-1"
                  placeholder={t('environment.actionName')}
                  value={action.name}
                  maxLength={MAX_NAME}
                  onChange={(e) => edit(index, { name: e.target.value })}
                />
                <button
                  type="button"
                  className="ui-icon-button ui-button-ghost"
                  aria-label={t('environment.moveUp')}
                  disabled={index === 0}
                  onClick={() => move(index, -1)}
                >
                  <ArrowIcon up />
                </button>
                <button
                  type="button"
                  className="ui-icon-button ui-button-ghost"
                  aria-label={t('environment.moveDown')}
                  disabled={index === actions.length - 1}
                  onClick={() => move(index, 1)}
                >
                  <ArrowIcon up={false} />
                </button>
                <button
                  type="button"
                  className="ui-icon-button ui-button-ghost hover:!text-status-error"
                  aria-label={t('environment.removeAction')}
                  onClick={() => onChange(actions.filter((a) => a.id !== action.id))}
                >
                  <CloseIcon />
                </button>
              </div>
              <textarea
                aria-label={t('environment.command')}
                className="ui-input min-h-16 w-full font-mono text-xs"
                placeholder="npm test"
                value={action.command}
                maxLength={MAX_COMMAND}
                spellCheck={false}
                onChange={(e) => edit(index, { command: e.target.value })}
              />
              <label className="flex items-center gap-2 text-xs text-secondary">
                {t('environment.directory')}
                <input
                  aria-label={t('environment.directory')}
                  className="ui-input min-w-0 flex-1 font-mono text-xs"
                  value={action.cwd}
                  maxLength={MAX_DIRECTORY}
                  spellCheck={false}
                  onChange={(e) => edit(index, { cwd: e.target.value })}
                />
              </label>
            </li>
          ))}
        </ol>
      )}
      <div className="flex flex-wrap items-center gap-3">
        <button
          type="button"
          className="ui-button ui-button-secondary"
          disabled={full}
          onClick={() =>
            onChange([...actions, { id: crypto.randomUUID(), name: '', command: '', cwd: '.' }])
          }
        >
          <span aria-hidden="true">+</span>
          {t('environment.addAction')}
        </button>
        {full ? (
          <p className="text-xs text-secondary">
            {t('environment.actionLimit', { number: MAX_ACTIONS })}
          </p>
        ) : null}
      </div>
    </div>
  );
}
