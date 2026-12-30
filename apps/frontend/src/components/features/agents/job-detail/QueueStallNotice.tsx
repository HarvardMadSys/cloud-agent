'use client';

import '@/lib/i18n/dictionaries/queueStall';

import { useT } from '@/components/providers';
import { Callout } from '@/components/ui/Callout';
import { WaitingLine } from './WaitingLine';

const STALL_TEXT = {
  execution_unconfigured: 'jobPage.queueStall.executionUnconfigured',
  queued_without_host: 'jobPage.queueStall.noHost',
  server_update: 'jobPage.queueStall.serverUpdate',
  server_removed: 'jobPage.queueStall.serverRemoved',
  queue_not_starting: 'jobPage.queueStall.notStarting',
  disk_full: 'jobPage.queueStall.diskFull',
  storage_low: 'jobPage.queueStall.storageLow',
  restore_failed: 'jobPage.queueStall.restoreFailed',
  server_full: 'jobPage.queueStall.serverFull',
} as const;

export type QueueStall = keyof typeof STALL_TEXT;

/**
 * Why a queued turn is not starting: a plain line for a full server, a warning for what an
 * administrator has to put right. `elsewhere`: a new task would start, so a turn whose server was
 * removed names that way out.
 */
export function QueueStallNotice({ stall, elsewhere }: { stall: QueueStall; elsewhere: boolean }) {
  const t = useT();
  if (stall === 'server_full') return <WaitingLine>{t(STALL_TEXT[stall])}</WaitingLine>;
  return (
    <Callout role="status" data-stall={stall} className="my-1 flex items-start gap-2 text-[13px]">
      <span className="mt-1.5 h-2 w-2 shrink-0 rounded-full bg-status-warning-mark" />
      <span>
        <span className="font-medium">{t('jobPage.queueStall.title')}</span> {t(STALL_TEXT[stall])}
        {stall === 'server_removed' && elsewhere && <> {t('jobPage.queueStall.newTask')}</>}
      </span>
    </Callout>
  );
}
