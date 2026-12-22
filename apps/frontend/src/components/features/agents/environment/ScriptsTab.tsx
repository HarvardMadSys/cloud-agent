'use client';

import { useT } from '@/components/providers';
import { suggestEnvironmentScript } from '@/lib/api/environments';
import type { EnvironmentConfig } from '@/lib/api/environments';

/** An environment's scripts in the order they run, each with its label and help. */
export const SCRIPTS = [
  ['setup_script', 'environment.installScript', 'environment.installHelp'],
  ['update_script', 'environment.updateScript', 'environment.updateHelp'],
  ['start_script', 'environment.startScript', 'environment.startHelp'],
  ['verify_script', 'environment.verifyScript', 'environment.verifyHelp'],
] as const;

/** A setup script that a lockfile in the repository suggests. */
export type ScriptSuggestion = { file: string; script: string };

/**
 * The environment dialog's Scripts tab: each script's field, setup scripts
 * suggested from the repository's lockfiles, and what the platform provides.
 */
export function ScriptsTab({
  titleId,
  value,
  busy,
  suggestions,
  setSuggestions,
  change,
  perform,
}: {
  /** The dialog title's id, from which each script's field takes its own. */
  titleId: string;
  value: EnvironmentConfig;
  busy: boolean;
  suggestions: ScriptSuggestion[] | null;
  setSuggestions: (suggestions: ScriptSuggestion[] | null) => void;
  change: (next: EnvironmentConfig) => void;
  perform: (action: () => Promise<unknown>) => Promise<void>;
}) {
  const t = useT();
  return (
    <div className="space-y-5">
      {SCRIPTS.map(([key, label, help]) => (
        <section key={key} className="space-y-2">
          <div className="flex flex-wrap items-end justify-between gap-2">
            <label htmlFor={`${titleId}-${key}`} className="text-sm font-medium text-foreground">
              {t(label)}
            </label>
            {key === 'setup_script' ? (
              <button
                type="button"
                className="ui-button ui-button-ghost ui-button-held text-xs"
                disabled={!value.repo}
                aria-disabled={busy}
                onClick={() =>
                  void perform(async () => {
                    setSuggestions((await suggestEnvironmentScript(value.repo!)).suggestions);
                  })
                }
              >
                {t('environment.suggestScript')}
              </button>
            ) : null}
          </div>
          <p className="text-xs text-secondary">{t(help)}</p>
          {key === 'setup_script' && suggestions ? (
            suggestions.length ? (
              <ul className="divide-y divide-border rounded-md border border-border text-sm">
                {suggestions.map((s) => (
                  <li key={s.file} className="flex flex-wrap items-center gap-2 px-3 py-2">
                    <span className="text-xs text-secondary">{s.file}</span>
                    <code className="min-w-0 flex-1 truncate">{s.script}</code>
                    <button
                      type="button"
                      className="ui-button ui-button-secondary text-xs"
                      onClick={() => {
                        change({ ...value, setup_script: s.script });
                        setSuggestions(null);
                      }}
                    >
                      {t('environment.useSuggestion')}
                    </button>
                  </li>
                ))}
              </ul>
            ) : (
              <p className="text-xs text-secondary">{t('environment.noSuggestion')}</p>
            )
          ) : null}
          <textarea
            id={`${titleId}-${key}`}
            className="ui-input min-h-24 w-full font-mono text-xs"
            value={value[key] ?? ''}
            maxLength={8000}
            spellCheck={false}
            onChange={(e) => change({ ...value, [key]: e.target.value })}
          />
        </section>
      ))}
      <details className="text-xs text-secondary">
        <summary className="cursor-pointer select-none hover:text-foreground">
          {t('environment.platformInfo')}
        </summary>
        <p className="mt-2 leading-5">{t('environment.platformDescription')}</p>
      </details>
    </div>
  );
}
