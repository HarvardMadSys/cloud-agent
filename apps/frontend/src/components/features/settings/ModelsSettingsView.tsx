'use client';

import { useState } from 'react';
import { useT } from '@/components/providers';
import { KeptSignInsCard } from './KeptSignInsCard';
import { ModelConnectionsSettings } from './ModelConnectionsSettings';
import { ProvidedModelsCard, useProvidedSources } from './ProvidedModelsCard';
import { SettingsPage } from './SettingsPage';

/**
 * The models an owner's tasks can run on. Where the deployment provides some,
 * they come first, and the owner's own connections fold away beneath them: a
 * key of one's own is then the exception. Where it provides none, the
 * connections are the page. Until it is known which, the page says it is
 * loading, so the section never folds under the reader; an answer that takes
 * too long is treated as none, so the owner is never kept from their own
 * connections, and arriving late it adds the list without folding anything.
 * Below them, the agents whose sign-in the deployment keeps for the owner's
 * chats, where there are any, each with Forget. Add connection is the page's
 * one action, in its header: the connections section draws it there.
 */
export function ModelsSettingsView() {
  const t = useT();
  const provided = useProvidedSources();
  const [actionSlot, setActionSlot] = useState<HTMLElement | null>(null);
  return (
    <SettingsPage
      title={t('settings.models.title')}
      description={t('settings.models.description')}
      action={<div ref={setActionSlot} className="contents" />}
    >
      {provided ? (
        <>
          <ProvidedModelsCard sources={provided} />
          <ModelConnectionsSettings folded={provided.length > 0} actionSlot={actionSlot} />
        </>
      ) : (
        <p role="status" className="mt-10 text-[13px] leading-5 text-muted">
          {t('common.loading')}
        </p>
      )}
      <KeptSignInsCard />
    </SettingsPage>
  );
}
