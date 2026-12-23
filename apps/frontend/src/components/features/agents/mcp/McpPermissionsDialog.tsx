'use client';

import { useState, type ReactNode, type RefObject } from 'react';
import { useT } from '@/components/providers';
import { DialogFrame } from '@/components/ui/DialogFrame';
import { DeferredMcpSessionPanel } from './DeferredMcpSessionPanel';

/**
 * Agents call MCP tools without asking, so denying a tool here is how an owner keeps one from the
 * agent.
 */
export function McpPermissionsDialog({
  jobId,
  threadId,
  onClose,
  returnFocus,
}: {
  jobId: string;
  threadId: string;
  onClose: () => void;
  /** The menu item that opened it is gone by then. */
  returnFocus?: RefObject<HTMLElement>;
}) {
  const t = useT();
  return (
    <DialogFrame
      title={t('attach.mcpPermissions')}
      description={t('attach.mcpPermissionsHint')}
      closeLabel={t('attach.mcpPermissionsClose')}
      onClose={onClose}
      returnFocus={returnFocus}
    >
      <DeferredMcpSessionPanel jobId={jobId} threadId={threadId} />
    </DialogFrame>
  );
}

/** `open` is absent before the conversation has a thread to bind tools to. */
export function useMcpPermissionsDialog(
  job: { id: string; threadId?: string | null },
  returnFocus?: RefObject<HTMLElement>,
): {
  open?: () => void;
  dialog: ReactNode;
} {
  const [shown, setShown] = useState(false);
  const threadId = job.threadId;
  if (!threadId) return { dialog: null };
  return {
    open: () => setShown(true),
    dialog: shown ? (
      <McpPermissionsDialog
        jobId={job.id}
        threadId={threadId}
        onClose={() => setShown(false)}
        returnFocus={returnFocus}
      />
    ) : null,
  };
}
