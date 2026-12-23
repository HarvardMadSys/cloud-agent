'use client';

// What `/context` opens before a conversation exists. Nothing is sent and the draft stays.

import Link from 'next/link';
import { useCallback, useState } from 'react';
import { useT } from '@/components/providers';
import { USAGE_PATH } from '@/components/features/settings/navigation';
import { DialogFrame } from '@/components/ui/DialogFrame';

const CONTEXT_INSIGHTS_HREF = `${USAGE_PATH}#settings-context-insights`;

function ContextCommandDialog({ onClose }: { onClose: () => void }) {
  const t = useT();
  return (
    <DialogFrame
      size="md"
      title={t('context.command.title')}
      closeLabel={t('context.command.close')}
      onClose={onClose}
      bodyDescribes
      footer={
        <Link
          href={CONTEXT_INSIGHTS_HREF}
          className="ui-button ui-button-secondary"
          onClick={onClose}
        >
          {t('context.command.openInsights')}
        </Link>
      }
    >
      <div className="space-y-2 text-sm text-secondary">
        <p>{t('context.command.noConversation')}</p>
        <p>{t('context.command.insights')}</p>
      </div>
    </DialogFrame>
  );
}

/** `/context` for a composer with no conversation yet; closing hands focus back to the box. */
export function useContextCommandDialog(refocus: () => void) {
  const [shown, setShown] = useState(false);
  const open = useCallback(() => setShown(true), []);
  const close = useCallback(() => {
    setShown(false);
    refocus();
  }, [refocus]);
  return { open, dialog: shown ? <ContextCommandDialog onClose={close} /> : null };
}
