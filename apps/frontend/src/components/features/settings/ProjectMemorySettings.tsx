'use client';

import { ErrorText } from '@/components/ui/ErrorText';
import { useCallback, useEffect, useId, useRef, useState } from 'react';
import { useAuth, useLocale } from '@/components/providers';
import { Select } from '@/components/ui/Select';
import { RefreshButton } from '@/components/ui/RefreshButton';
import { memoryProjectLabel } from '@/lib/api/memoryProjectLabels';
import { MemoryScopePanel } from './MemoryScopePanel';
import { SettingsGroup, SettingsRow, SettingsSection } from './layout';
import { memoryProjects } from './settingsReads';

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
  const [projects, setProjects] = useState(() => memoryProjects.last(account) ?? []);
  const [repo, setRepo] = useState(projects[0] ?? '');
  const [loading, setLoading] = useState(false);
  const [error, setError] = useState(false);
  /** The read sent last: the only one that may land, and none once the page is left. */
  const latest = useRef(0);
  const selectId = useId();
  const [slot, setSlot] = useState<HTMLElement | null>(null);

  const loadProjects = useCallback(
    async (opening = false) => {
      const request = ++latest.current;
      setLoading(!opening || memoryProjects.last(account) === null);
      setError(false);
      try {
        const next = await (opening ? memoryProjects.read : memoryProjects.reread)(account);
        if (request !== latest.current) return;
        setProjects(next);
        setRepo((current) => (next.includes(current) ? current : (next[0] ?? '')));
      } catch {
        if (request === latest.current) setError(true);
      } finally {
        if (request === latest.current) setLoading(false);
      }
    },
    [account],
  );

  useEffect(() => {
    void loadProjects(true);
    return () => {
      latest.current += 1;
    };
  }, [loadProjects]);

  const notice = loading ? (
    <span role="status">{t('settings.projectMemory.loadingProjects')}</span>
  ) : error ? (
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
            onValueChange={setRepo}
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
            onClick={() => void loadProjects()}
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
