'use client';

import { useEffect, useState } from 'react';
import { useT } from '@/components/providers';
import { getAgentConfig, type ProvidedModelSourceApi } from '@/lib/api/agents';
import { providedSources } from '../agents/composer/providedModels';
import { SettingsGroup, SettingsRow, SettingsSection } from './layout';

/** How long the page waits for `/config` before going on without it. */
export const PROVIDED_WAIT_MS = 4000;

/**
 * The provided sources that offer this owner a model. `null` while `/config`
 * is awaited; none where the deployment provides nothing, when that cannot be
 * read (the composer says what went wrong), or when the answer is slow enough
 * that the page should not keep an owner from their own connections. A late
 * answer still counts when it comes.
 */
export function useProvidedSources(): ProvidedModelSourceApi[] | null {
  const [sources, setSources] = useState<ProvidedModelSourceApi[] | null>(null);

  useEffect(() => {
    let active = true;
    const waited = window.setTimeout(() => setSources((known) => known ?? []), PROVIDED_WAIT_MS);
    void getAgentConfig()
      .then((config) => providedSources(config).filter((source) => source.models.length > 0))
      .catch(() => [])
      .then((found) => {
        window.clearTimeout(waited);
        if (active) setSources(found);
      });
    return () => {
      active = false;
      window.clearTimeout(waited);
    };
  }, []);

  return sources;
}

/**
 * The models this deployment provides to the owner, by name and nothing else:
 * a section with one row for each model. Where they come from is not the
 * owner's concern, so the section says nothing of the deployment; the model
 * picker says what is left of today's budget. A source is named only when
 * there is more than one, to tell apart two that list the same model.
 */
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
