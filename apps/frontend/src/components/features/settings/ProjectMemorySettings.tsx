'use client';

import { ErrorText } from '@/components/ui/ErrorText';
import { useCallback, useEffect, useId, useRef, useState } from 'react';
import { useAuth, useLocale } from '@/components/providers';
import { Select } from '@/components/ui/Select';
import { getMemoryProjects } from '@/lib/api/agentMemory';
import { MemoryScopePanel } from './MemoryScopePanel';
import { RefreshIcon } from './icons';
import { SettingsGroup, SettingsRow, SettingsSection } from './layout';

/** Per-repository memory, chosen from the repositories the user has worked in. */
export function ProjectMemorySettings() {
  const { state } = useAuth();
  const { t } = useLocale();
  const userId = state.user?.id;

  return userId ? (
    <ProjectMemorySelector key={`user:${userId}`} />
  ) : (
    <SettingsSection title={t('settings.projectMemory.hint')}>
      <SettingsGroup>
        <SettingsRow description={t('settings.memory.signIn')} />
      </SettingsGroup>
    </SettingsSection>
  );
}

function ProjectMemorySelector() {
  const { t } = useLocale();
  const [projects, setProjects] = useState<string[]>([]);
  const [repo, setRepo] = useState('');
  const [loading, setLoading] = useState(false);
  const [error, setError] = useState(false);
  const request = useRef<AbortController | null>(null);
  const mounted = useRef(false);
  const selectId = useId();
  const [slot, setSlot] = useState<HTMLElement | null>(null);

  const loadProjects = useCallback(async () => {
    request.current?.abort();
    const controller = new AbortController();
    request.current = controller;
    setLoading(true);
    setError(false);
    try {
      const next = await getMemoryProjects(controller.signal);
      if (!mounted.current || controller.signal.aborted) return;
      setProjects(next);
      setRepo((current) => (next.includes(current) ? current : (next[0] ?? '')));
    } catch {
      if (mounted.current && !controller.signal.aborted) setError(true);
    } finally {
      if (mounted.current && !controller.signal.aborted) setLoading(false);
    }
  }, []);

  useEffect(() => {
    mounted.current = true;
    void loadProjects();
    return () => {
      mounted.current = false;
      request.current?.abort();
    };
  }, [loadProjects]);

  // With a project chosen this is a line under the label; with none, the group's one row.
  const notice = loading ? (
    <span role="status">{t('settings.projectMemory.loadingProjects')}</span>
  ) : error ? (
    <ErrorText as="span" role="alert">
      {t('settings.projectMemory.projectsError')}
    </ErrorText>
  ) : null;

  // The section is drawn here, not by the panel, so the select stays mounted,
  // and keeps focus, when the project changes. The panel puts Clear in `slot`.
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
            className="ui-input min-h-8 w-56 max-w-full text-[13px] [@media(pointer:coarse)]:min-h-11"
            options={[
              ...(projects.length
                ? []
                : [{ value: '', label: t('settings.projectMemory.select') }]),
              ...projects.map((project) => ({ value: project, label: project })),
            ]}
          />
          <button
            type="button"
            onClick={() => void loadProjects()}
            disabled={loading}
            aria-label={t('settings.projectMemory.refreshProjects')}
            title={t('settings.projectMemory.refreshProjects')}
            className="ui-icon-button ui-button-ghost min-h-8 min-w-8 [@media(pointer:coarse)]:min-h-11 [@media(pointer:coarse)]:min-w-11"
          >
            <RefreshIcon />
          </button>
          <span ref={setSlot} className="contents" />
        </>
      }
    >
      {repo ? (
        <MemoryScopePanel key={repo} repo={repo} headerSlot={slot} />
      ) : (
        <SettingsGroup>
          <SettingsRow description={notice ?? t('settings.projectMemory.noProjects')} />
        </SettingsGroup>
      )}
    </SettingsSection>
  );
}
