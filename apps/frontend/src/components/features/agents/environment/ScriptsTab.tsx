'use client';

import { Disclosure } from '@/components/ui/Disclosure';
import { FIELD_HINT, FormField } from '@/components/ui/FormField';
import { useT } from '@/components/providers';
import { suggestEnvironmentScript } from '@/lib/api/environments';
import type { EnvironmentConfig } from '@/lib/api/environments';

/** In the order they run. */
export const SCRIPTS = [
  ['setup_script', 'environment.installScript', 'environment.installHelp'],
  ['update_script', 'environment.updateScript', 'environment.updateHelp'],
  ['start_script', 'environment.startScript', 'environment.startHelp'],
  ['verify_script', 'environment.verifyScript', 'environment.verifyHelp'],
] as const;

/** A setup script that a lockfile in the repository suggests. */
export type ScriptSuggestion = { file: string; script: string };

export function ScriptsTab({
  value,
  busy,
  suggestions,
  setSuggestions,
  change,
  perform,
}: {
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
        <section key={key}>
          <FormField
            label={t(label)}
            action={
              key === 'setup_script' ? (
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
              ) : null
            }
          >
            {(control) => (
              <>
                {/* Over the box, by its label: the box is tall, and grows. */}
                <p id={`${control.id}-help`} className={FIELD_HINT}>
                  {t(help)}
                </p>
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
                  {...control}
                  aria-describedby={`${control.id}-help`}
                  className="ui-input min-h-24 w-full font-mono text-xs"
                  value={value[key] ?? ''}
                  maxLength={8000}
                  spellCheck={false}
                  onChange={(e) => change({ ...value, [key]: e.target.value })}
                />
              </>
            )}
          </FormField>
        </section>
      ))}
      <Disclosure className="text-xs text-secondary" summary={t('environment.platformInfo')}>
        <p className="mt-2 leading-5">{t('environment.platformDescription')}</p>
      </Disclosure>
    </div>
  );
}
