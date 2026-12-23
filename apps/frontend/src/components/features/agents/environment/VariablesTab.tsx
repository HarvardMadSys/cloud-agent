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
import { Callout } from '@/components/ui/Callout';

/** The variables a .env import would add or replace, and the versions it was compared with. */
export type ImportPreview = Awaited<ReturnType<typeof previewEnvironmentImport>>;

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
  global: boolean;
  team: EnvironmentTeam | null;
  variables: VariableEdit[];
  changeVariables: (next: VariableEdit[]) => void;
  busy: boolean;
  /** The button that opens and closes the import, which keeps focus once it is done. */
  importToggle: RefObject<HTMLButtonElement>;
  importing: boolean;
  setImporting: (importing: boolean) => void;
  dotenv: string;
  setDotenv: (dotenv: string) => void;
  preview: ImportPreview | null;
  setPreview: (preview: ImportPreview | null) => void;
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
        // A team environment uses each member's own globals only at run time, so yours are not part
        // of it.
        inherited={global || team ? [] : globals.variables}
      />
      {team ? (
        <Callout className="space-y-1 text-xs leading-5">
          <p>{t('environment.teamSecrets', { team: team.name })}</p>
          <p className="text-secondary">{t('environment.teamGlobals')}</p>
        </Callout>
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
                {preview.variables.map((v) => (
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
                        setPreview({
                          ...preview,
                          variables: preview.variables.map((item) =>
                            item.name === v.name ? { ...item, secret: next === 'secret' } : item,
                          ),
                        })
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
                      await previewEnvironmentImport(
                        global ? null : current.id,
                        current.revision,
                        dotenv,
                      ),
                    );
                  })
                }
              >
                {t('environment.previewImport')}
              </button>
              {preview ? (
                <button
                  type="button"
                  disabled={preview.variables.some((item) => item.secret && !item.secret_allowed)}
                  aria-disabled={busy}
                  className="ui-button ui-button-primary ui-button-held"
                  onClick={() =>
                    void perform(async () => {
                      const current = await ensureSaved();
                      // The version previewed, which may be newer than the one this editor opened
                      // with, or the one just saved.
                      const revision = Math.max(current.revision, preview.revision);
                      adopt(
                        await importEnvironmentVariables(
                          global ? null : current.id,
                          revision,
                          global ? revision : preview.global_revision,
                          dotenv,
                          preview.variables.filter((v) => !v.secret).map((v) => v.name),
                        ),
                      );
                      setDotenv('');
                      setPreview(null);
                      setImporting(false);
                      importToggle.current?.focus();
                    })
                  }
                >
                  {variableCount(t, preview.variables.length, 'import')}
                </button>
              ) : null}
            </div>
          </div>
        ) : null}
      </Disclosing>
    </div>
  );
}
