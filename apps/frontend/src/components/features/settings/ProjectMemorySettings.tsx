'use client';

import { ErrorText } from '@/components/ui/ErrorText';
import { useId, useState } from 'react';
import { useAuth, useLocale } from '@/components/providers';
import { useRead } from '@/components/providers/useRead';
import { Select } from '@/components/ui/Select';
import { RefreshButton } from '@/components/ui/RefreshButton';
import { memoryProjectLabel } from '@/lib/api/memoryProjectLabels';
import { MemoryScopePanel } from './MemoryScopePanel';
import { SettingsGroup, SettingsRow, SettingsSection } from '@/components/ui/SettingsRows';
import { memoryProjects } from '@/components/features/agents/settingsReads';

const NONE: string[] = [];

/** Per-repository or Named Project memory, chosen from scopes the user works in. */
export function ProjectMemorySettings() {
  const { state } = useAuth();
  const { t } = useLocale();
  const userId = state.user?.id;

  return userId ? (
    <ProjectMemorySelector key={`user:${userId}`} account={userId} />
  ) : (
    <SettingsSection title={t('settings.projectMemory.hint')}>
      <SettingsGroup>
        <SettingsRow description={t('settings.memory.signIn')} />
      </SettingsGroup>
    </SettingsSection>
  );
}

function ProjectMemorySelector({ account }: { account: string }) {
  const { t } = useLocale();
  const read = useRead(memoryProjects, []);
  const projects = read.data ?? NONE;
  const loading = read.loading || read.refreshing;
  const [chosen, setChosen] = useState(projects[0] ?? '');
  // One that is no longer listed gives way to the first, for good.
  const repo = projects.includes(chosen) ? chosen : (projects[0] ?? '');
  if (repo !== chosen) setChosen(repo);
  const selectId = useId();
  const [slot, setSlot] = useState<HTMLElement | null>(null);

  const notice = loading ? (
    <span role="status">{t('settings.projectMemory.loadingProjects')}</span>
  ) : read.error !== null ? (
    <ErrorText as="span" role="alert">
      {t('settings.projectMemory.projectsError')}
    </ErrorText>
  ) : null;

  const selectedLabel = memoryProjectLabel(repo);

  return (
    <SettingsSection
      title={t('settings.projectMemory.hint')}
      description={repo ? notice : undefined}
      action={
        <>
          <label htmlFor={selectId} className="sr-only">
            {t('settings.projectMemory.project')}
          </label>
          <Select
            id={selectId}
            value={repo}
            onValueChange={setChosen}
            disabled={loading || projects.length === 0}
            className="ui-input w-56 max-w-full text-[13px]"
            options={[
              ...(projects.length
                ? []
                : [{ value: '', label: t('settings.projectMemory.select') }]),
              ...projects.map((project) => ({
                value: project,
                label: memoryProjectLabel(project),
              })),
            ]}
          />
          <RefreshButton
            label={t('settings.projectMemory.refreshProjects')}
            busy={loading}
            onClick={() => void read.refresh()}
          />
          <span ref={setSlot} className="contents" />
        </>
      }
    >
      {repo ? (
        <MemoryScopePanel
          key={repo}
          account={account}
          repo={repo}
          scopeLabel={selectedLabel}
          headerSlot={slot}
        />
      ) : (
        <SettingsGroup>
          <SettingsRow description={notice ?? t('settings.projectMemory.noProjects')} />
        </SettingsGroup>
      )}
    </SettingsSection>
  );
}
