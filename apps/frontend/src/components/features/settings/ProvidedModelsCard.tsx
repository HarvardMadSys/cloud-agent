'use client';

import { useEffect, useMemo, useState } from 'react';
import { useT } from '@/components/providers';
import type { ProvidedModelSourceApi } from '@/lib/api/agents';
import { providedSources } from '@/components/features/agents/models/providedModels';
import { useAgentConfig } from '../agents/useAgentConfig';
import { SettingsGroup, SettingsRow, SettingsSection } from '@/components/ui/SettingsRows';
import '@/lib/i18n/dictionaries/providedModels';

/** How long the page waits for `/config` before going on without it. */
export const PROVIDED_WAIT_MS = 4000;

/**
 * The provided sources that offer this owner a model; `null` while `/config` is awaited. None if
 * it fails or is slow, so the owner is not kept from their own connections; a late answer still
 * counts.
 */
export function useProvidedSources(): ProvidedModelSourceApi[] | null {
  const { data: config, isError } = useAgentConfig();
  const [waited, setWaited] = useState(false);

  useEffect(() => {
    const timer = window.setTimeout(() => setWaited(true), PROVIDED_WAIT_MS);
    return () => window.clearTimeout(timer);
  }, []);

  const found = useMemo(
    () => (config ? providedSources(config).filter((source) => source.models.length > 0) : null),
    [config],
  );
  if (found) return found;
  return isError || waited ? NONE : null;
}

const NONE: ProvidedModelSourceApi[] = [];

/** The models this deployment provides. A source is named only when there are several. */
export function ProvidedModelsCard({ sources }: { sources: ProvidedModelSourceApi[] }) {
  const t = useT();
  if (sources.length === 0) return null;
  const named = sources.length > 1;
  return (
    <SettingsSection title={t('provided.title')}>
      {sources.map((source, index) => (
        <div key={source.id}>
          {named ? (
            <h3
              className={`text-[13px] font-medium leading-5 text-foreground/80 ${index > 0 ? 'mt-6' : 'mt-3'}`}
            >
              {source.name}
            </h3>
          ) : null}
          <SettingsGroup as="ul" aria-label={source.name}>
            {source.models.map((model) => (
              <SettingsRow key={model} as="li" mono title={model} />
            ))}
          </SettingsGroup>
        </div>
      ))}
    </SettingsSection>
  );
}
