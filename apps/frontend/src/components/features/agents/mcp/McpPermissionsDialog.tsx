'use client';

import { useId, useRef, useState, type ReactNode, type RefObject } from 'react';
import { createPortal } from 'react-dom';
import { useT } from '@/components/providers';
import { useModalDialog } from '@/components/ui/useModalDialog';
import { McpSessionPanel } from './McpSessionPanel';
import { ExitGhost } from '@/lib/exitGhost';

/**
 * One conversation's per-tool Allow and Deny. Agents call MCP tools without
 * asking, so denying a tool here is how an owner keeps one from the agent.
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
  /** Where focus goes on close: the menu item that opened it is gone by then. */
  returnFocus?: RefObject<HTMLElement>;
}) {
  const t = useT();
  const id = useId();
  const panel = useRef<HTMLDivElement>(null);
  useModalDialog(panel, { onClose, initialFocus: 'button[data-close]', returnFocus });

  if (typeof document === 'undefined') return null;
  return createPortal(
    <div className="fixed inset-0 z-[60] flex items-center justify-center p-4">
      <button
        type="button"
        tabIndex={-1}
        aria-label={t('attach.mcpPermissionsClose')}
        onClick={onClose}
        className="ui-scrim absolute inset-0 cursor-default bg-gray-900/25 backdrop-blur-[2px] dark:bg-black/50"
      />
      <div
        ref={panel}
        role="dialog"
        aria-modal="true"
        aria-labelledby={`${id}-title`}
        aria-describedby={`${id}-description`}
        className="ui-dialog-panel relative flex max-h-full w-full max-w-xl flex-col overflow-hidden rounded-2xl border border-border bg-surface shadow-card"
      >
        <div className="flex shrink-0 items-start justify-between gap-3 px-6 pb-2 pt-5">
          <div className="min-w-0">
            <h2 id={`${id}-title`} className="text-lg font-semibold text-foreground">
              {t('attach.mcpPermissions')}
            </h2>
            <p id={`${id}-description`} className="mt-1 text-sm text-secondary">
              {t('attach.mcpPermissionsHint')}
            </p>
          </div>
          <button
            type="button"
            data-close
            onClick={onClose}
            className="ui-focus-ring shrink-0 rounded-lg px-2 py-1 text-sm text-secondary hover:text-foreground"
          >
            {t('attach.mcpPermissionsClose')}
          </button>
        </div>
        <div className="min-h-0 overflow-y-auto px-6 pb-5">
          <McpSessionPanel jobId={jobId} threadId={threadId} active />
        </div>
      </div>
      <ExitGhost />
    </div>,
    document.body,
  );
}

/**
 * The conversation's permissions dialog and what opens it: ``open`` is absent
 * before the conversation has a thread to bind tools to.
 */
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
