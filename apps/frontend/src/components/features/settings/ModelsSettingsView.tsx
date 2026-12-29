'use client';

import { useCallback, useState } from 'react';
import { useT } from '@/components/providers';
import { LoadingLine } from '@/components/ui/LoadingLine';
import { BelowRead } from '@/components/ui/BelowRead';
import { useAgentConfig } from '../agents/useAgentConfig';
import { KeptSignInsCard } from './KeptSignInsCard';
import { ModelConnectionsSettings } from './ModelConnectionsSettings';
import { ProvidedModelsCard, useProvidedSources } from './ProvidedModelsCard';
import { SettingsPage } from '@/components/ui/SettingsPage';
import '@/lib/i18n/dictionaries/settings';

/**
 * The models an owner's tasks can run on: those the deployment provides first, with the owner's
 * own connections folded beneath them, or just the connections where it provides none. All are read
 * at once; the connections are drawn when it is known whether they are folded.
 */
export function ModelsSettingsView() {
  const t = useT();
  const { data: agentConfig } = useAgentConfig();
  const provided = useProvidedSources();
  const [actionSlot, setActionSlot] = useState<HTMLElement | null>(null);
  const [settled, setSettled] = useState(false);
  const onSettled = useCallback(() => setSettled(true), []);
  return (
    <SettingsPage
      title={t('settings.models.title')}
      action={<div ref={setActionSlot} className="contents" />}
    >
      {provided ? (
        <ProvidedModelsCard sources={provided} />
      ) : (
        <LoadingLine className="mt-10 text-[13px] leading-5">{t('common.loading')}</LoadingLine>
      )}
      <ModelConnectionsSettings
        folded={provided && provided.length > 0}
        actionSlot={actionSlot}
        onSettled={onSettled}
      />
      <BelowRead ready={settled}>
        <KeptSignInsCard config={agentConfig ?? null} />
      </BelowRead>
    </SettingsPage>
  );
}
