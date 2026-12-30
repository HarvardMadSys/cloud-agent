'use client';

import '@/lib/i18n/dictionaries/environment';
import { useId, useState } from 'react';
import { useT } from '@/components/providers';
import { EmptyState } from '@/components/ui/EmptyState';
import { FormField } from '@/components/ui/FormField';
import { LoadingLine } from '@/components/ui/LoadingLine';
import { SegmentedControl } from '@/components/ui/SegmentedControl';
import type { EnvironmentConfig, EnvironmentVariable, VariableEdit } from '@/lib/api/environments';
import { EnvironmentActions } from '../environment/EnvironmentActions';
import { SCRIPTS } from '../environment/ScriptsTab';
import { VariableEditor } from '../environment/VariableEditor';
import '@/lib/i18n/dictionaries/environmentEditor';
import '@/lib/i18n/dictionaries/environmentActions';

export type ProjectEnvSubTab = 'variables' | 'scripts' | 'actions';

export function ProjectEnvironmentTab({
  savedProjectId,
  loading,
  value,
  variables,
  inheritedGlobals,
  busy,
  subTab,
  onSubTabChange,
  onChangeValue,
  onChangeVariables,
}: {
  savedProjectId: string | null;
  loading: boolean;
  value: EnvironmentConfig | null;
  variables: VariableEdit[];
  inheritedGlobals: EnvironmentVariable[];
  busy: boolean;
  subTab: ProjectEnvSubTab;
  onSubTabChange: (tab: ProjectEnvSubTab) => void;
  onChangeValue: (next: EnvironmentConfig) => void;
  onChangeVariables: (next: VariableEdit[]) => void;
}) {
  const t = useT();
  const subTabId = useId();
  const [, setTick] = useState(0);

  if (!savedProjectId) {
    return (
      <EmptyState boxed className="text-xs leading-5">
        {t('projects.envCreateFirst')}
      </EmptyState>
    );
  }
  if (loading || !value) {
    return <LoadingLine>{t('projects.envLoading')}</LoadingLine>;
  }

  return (
    <div className="space-y-4">
      <p className="rounded-lg bg-surface-muted px-3 py-2 text-xs leading-5 text-secondary">
        {t('projects.envHint')}
      </p>

      <SegmentedControl
        kind="tab"
        size="sm"
        idPrefix={subTabId}
        onePanel
        label={t('environment.tabs')}
        items={[
          { value: 'variables', label: t('environment.tab.variables') },
          { value: 'scripts', label: t('environment.tab.scripts') },
          { value: 'actions', label: t('environment.tab.actions') },
        ]}
        value={subTab}
        onChange={(next) => {
          onSubTabChange(next);
          setTick((v) => v + 1);
        }}
      />

      <fieldset disabled={busy} className="m-0 min-w-0 border-0 p-0">
        {subTab === 'variables' ? (
          <VariableEditor
            values={variables}
            onChange={onChangeVariables}
            inherited={inheritedGlobals}
          />
        ) : subTab === 'scripts' ? (
          <div className="space-y-4">
            {SCRIPTS.map(([key, label, help]) => (
              <FormField key={key} label={t(label)} about={t(help)}>
                {(control) => (
                  <textarea
                    {...control}
                    className="ui-input ui-input-code min-h-24 w-full"
                    value={value[key] ?? ''}
                    spellCheck={false}
                    onChange={(event) => onChangeValue({ ...value, [key]: event.target.value })}
                  />
                )}
              </FormField>
            ))}
          </div>
        ) : (
          <EnvironmentActions
            actions={value.actions}
            onChange={(actions) => onChangeValue({ ...value, actions })}
          />
        )}
      </fieldset>
    </div>
  );
}
