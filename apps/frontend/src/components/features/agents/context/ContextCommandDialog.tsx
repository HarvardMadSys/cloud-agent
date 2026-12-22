'use client';

// What `/context` opens before a conversation exists. Nothing is sent and the draft stays.

import Link from 'next/link';
import { useCallback, useId, useRef, useState } from 'react';
import { useT } from '@/components/providers';
import { DialogCloseButton } from '@/components/ui/DialogCloseButton';
import { useModalDialog } from '@/components/ui/useModalDialog';
import { ExitGhost } from '@/lib/exitGhost';

const CONTEXT_INSIGHTS_HREF = '/settings/usage#settings-context-insights';

function ContextCommandDialog({ onClose }: { onClose: () => void }) {
  const t = useT();
  const panel = useRef<HTMLDivElement>(null);
  const titleId = useId();
  const bodyId = useId();
  useModalDialog(panel, { onClose, initialFocus: 'button[data-close]' });
  return (
    <div className="ui-scrim fixed inset-0 z-[60] flex items-center justify-center p-4">
      <div
        ref={panel}
        role="dialog"
        aria-modal="true"
        aria-labelledby={titleId}
        aria-describedby={bodyId}
        className="ui-dialog-panel ui-card w-full max-w-md p-5"
      >
        <div className="flex items-center justify-between gap-4">
          <h2 id={titleId} className="min-w-0 text-base font-semibold text-foreground">
            {t('context.command.title')}
          </h2>
          <DialogCloseButton label={t('context.command.close')} data-close onClick={onClose} />
        </div>
        <div id={bodyId} className="mt-2 space-y-2 text-sm text-secondary">
          <p>{t('context.command.noConversation')}</p>
          <p>{t('context.command.insights')}</p>
        </div>
        <div className="mt-4 flex flex-wrap justify-end gap-2">
          <Link
            href={CONTEXT_INSIGHTS_HREF}
            className="ui-button ui-button-secondary"
            onClick={onClose}
          >
            {t('context.command.openInsights')}
          </Link>
        </div>
      </div>
      <ExitGhost />
    </div>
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
