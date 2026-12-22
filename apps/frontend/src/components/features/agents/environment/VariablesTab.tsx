'use client';

import type { RefObject } from 'react';
import { useT } from '@/components/providers';
import { Disclosing } from '@/components/ui/Disclosing';
import { Select } from '@/components/ui/Select';
import { importEnvironmentVariables, previewEnvironmentImport } from '@/lib/api/environments';
import type { EnvironmentConfig, EnvironmentTeam, VariableEdit } from '@/lib/api/environments';
import { ArrowIcon } from './EnvironmentActions';
import { variableCount } from './EnvironmentStatus';
import { kindOptions, VariableEditor } from './VariableEditor';
import { ErrorText } from '@/components/ui/ErrorText';

/** A variable a .env import would add or replace, as its preview lists it. */
export type ImportPreview = {
  name: string;
  operation: string;
  secret: boolean;
  secret_allowed: boolean;
};

/**
 * The environment dialog's Variables tab: the variables, what a team
 * environment does with secrets and globals, and an import from a .env file.
 */
export function VariablesTab({
  value,
  globals,
  global,
  team,
  variables,
  changeVariables,
  busy,
  importToggle,
  importing,
  setImporting,
  dotenv,
  setDotenv,
  preview,
  setPreview,
  save,
  ensureSaved,
  adopt,
  perform,
}: {
  value: EnvironmentConfig;
  globals: EnvironmentConfig;
  /** Whether these are the owner's global variables. */
  global: boolean;
  /** The team that owns the environment, if one does. */
  team: EnvironmentTeam | null;
  variables: VariableEdit[];
  changeVariables: (next: VariableEdit[]) => void;
  busy: boolean;
  /** The button that opens and closes the import, which keeps focus once it is done. */
  importToggle: RefObject<HTMLButtonElement>;
  importing: boolean;
  setImporting: (importing: boolean) => void;
  /** The .env text to import. */
  dotenv: string;
  setDotenv: (dotenv: string) => void;
  preview: ImportPreview[] | null;
  setPreview: (preview: ImportPreview[] | null) => void;
  save: () => Promise<EnvironmentConfig>;
  ensureSaved: () => Promise<EnvironmentConfig>;
  adopt: (next: EnvironmentConfig) => void;
  perform: (action: () => Promise<unknown>) => Promise<void>;
}) {
  const t = useT();
  return (
    <div className="space-y-4">
      <VariableEditor
        values={variables}
        onChange={changeVariables}
        // A team environment uses each member's own globals only at run
        // time, so yours are not shown as part of it.
        inherited={global || team ? [] : globals.variables}
      />
      {team ? (
        <div className="space-y-1 rounded-lg border border-status-warning/40 bg-status-warning/5 px-3 py-2 text-xs leading-5">
          <p className="text-foreground">{t('environment.teamSecrets', { team: team.name })}</p>
          <p className="text-secondary">{t('environment.teamGlobals')}</p>
        </div>
      ) : null}
      <Disclosing open={importing} className="rounded-lg border border-border">
        <button
          ref={importToggle}
          type="button"
          aria-expanded={importing}
          onClick={() => setImporting(!importing)}
          className="ui-press-wide flex w-full items-center justify-between rounded-lg px-3 py-2 text-left text-sm font-medium hover:bg-surface-hover"
        >
          {t('environment.importEnv')}
          <ArrowIcon up={importing} />
        </button>
        {importing ? (
          <div data-disclosure-body="" className="space-y-3 border-t border-border p-3">
            <p className="text-xs text-secondary">{t('environment.importHint')}</p>
            <textarea
              aria-label={t('environment.dotenv')}
              className="ui-input min-h-28 w-full font-mono text-xs"
              placeholder={'API_URL=https://example.com\nAPI_TOKEN=…'}
              value={dotenv}
              autoComplete="off"
              spellCheck={false}
              onChange={(e) => {
                setDotenv(e.target.value);
                setPreview(null);
              }}
            />
            {!value.id && !global ? (
              <p className="text-xs text-secondary">{t('environment.importSavesFirst')}</p>
            ) : null}
            {preview ? (
              <ul className="divide-y divide-border rounded-md border border-border text-sm">
                {preview.map((v) => (
                  <li key={v.name} className="flex flex-wrap items-center gap-2 px-3 py-2">
                    <code className="min-w-0 flex-1 truncate">{v.name}</code>
                    <span className="text-xs text-secondary">
                      {v.operation === 'replace'
                        ? t('environment.importReplace')
                        : t('environment.importAdd')}
                    </span>
                    <Select
                      aria-label={`${t('environment.type')} ${v.name}`}
                      className="ui-input"
                      value={v.secret ? 'secret' : 'ordinary'}
                      onValueChange={(next) =>
                        setPreview(
                          preview.map((item) =>
                            item.name === v.name ? { ...item, secret: next === 'secret' } : item,
                          ),
                        )
                      }
                      options={kindOptions(t)}
                    />
                    {v.secret && !v.secret_allowed ? (
                      <ErrorText as="span" role="alert" className="w-full text-xs">
                        {t('environment.shortSecret')}
                      </ErrorText>
                    ) : null}
                  </li>
                ))}
              </ul>
            ) : null}
            <div className="flex flex-wrap gap-2">
              <button
                type="button"
                disabled={!dotenv.trim()}
                aria-disabled={busy}
                className="ui-button ui-button-secondary ui-button-held"
                onClick={() =>
                  void perform(async () => {
                    const current = global || value.id ? value : await save();
                    setPreview(
                      (
                        await previewEnvironmentImport(
                          global ? null : current.id,
                          current.revision,
                          dotenv,
                        )
                      ).variables,
                    );
                  })
                }
              >
                {t('environment.previewImport')}
              </button>
              {preview ? (
                <button
                  type="button"
                  disabled={preview.some((item) => item.secret && !item.secret_allowed)}
                  aria-disabled={busy}
                  className="ui-button ui-button-primary ui-button-held"
                  onClick={() =>
                    void perform(async () => {
                      const current = await ensureSaved();
                      adopt(
                        await importEnvironmentVariables(
                          global ? null : current.id,
                          current.revision,
                          global ? current.revision : globals.revision,
                          dotenv,
                          preview.filter((item) => !item.secret).map((item) => item.name),
                        ),
                      );
                      setDotenv('');
                      setPreview(null);
                      setImporting(false);
                      // This button closes with the import; its toggle stays.
                      importToggle.current?.focus();
                    })
                  }
                >
                  {variableCount(t, preview.length, 'import')}
                </button>
              ) : null}
            </div>
          </div>
        ) : null}
      </Disclosing>
    </div>
  );
}
