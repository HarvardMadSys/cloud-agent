'use client';

import { useCallback, useEffect, useRef, useState } from 'react';

import { getAdminSandbox, type AdminSandboxDetail } from '@/lib/api/adminSandboxes';
import { useConfirm } from '@/components/ui/useConfirm';
import { getErrorMessage } from '@/lib/utils/errors';
import { LoadingLine } from '@/components/ui/LoadingLine';
import { SECTION_HEADING } from '@/components/ui/Section';

import { Notice } from '../console';
import { accessDenied, ADMIN_CONFIRM, BUTTON } from '../shared';

import { sandboxQuestion } from './actionLabels';
import { SandboxControls } from './SandboxControls';
import {
  DeletionArchiveReceipt,
  DeletionAttempts,
  SandboxDeletionNotes,
} from './SandboxDeletionNotes';
import { SandboxMembers } from './SandboxMembers';
import { SandboxStateNotes } from './SandboxStateNotes';
import {
  applySandboxAction,
  REVIEW_FRESHNESS_MS,
  sandboxActionBlocked,
  sandboxActionState,
  type SandboxAction,
} from './sandboxActions';
import { actionConfirmation } from './sandboxConfirmations';

const REFRESH_MS = 30_000;

export function SandboxManagement({
  sandboxId,
  nowMs,
  autoRefresh = true,
  onDenied,
  onChanged,
}: {
  sandboxId: string;
  nowMs: number;
  autoRefresh?: boolean;
  onDenied: () => void;
  onChanged: () => void;
}) {
  const [detail, setDetail] = useState<AdminSandboxDetail | null>(null);
  const [observedAtMs, setObservedAtMs] = useState(0);
  const [loading, setLoading] = useState(true);
  const [pendingAction, setPendingAction] = useState<SandboxAction | null>(null);
  const [error, setError] = useState<string | null>(null);
  const request = useRef<AbortController | null>(null);
  const action = useRef<AbortController | null>(null);
  const accessRevoked = useRef(false);
  // No read runs while a question is open: what it asks about is what the action sends.
  const asking = useRef(false);
  const { confirm, confirmation: question } = useConfirm(ADMIN_CONFIRM);
  const autoRefreshEnabled = useRef(autoRefresh);

  useEffect(() => {
    autoRefreshEnabled.current = autoRefresh;
  }, [autoRefresh]);

  const clearAccess = useCallback(() => {
    accessRevoked.current = true;
    request.current?.abort();
    action.current?.abort();
    request.current = null;
    action.current = null;
    setDetail(null);
    setError(null);
    setLoading(false);
    setPendingAction(null);
    onDenied();
  }, [onDenied]);

  const load = useCallback(async () => {
    if (accessRevoked.current || request.current || action.current || asking.current) return;
    const controller = new AbortController();
    request.current = controller;
    setLoading(true);
    try {
      const next = await getAdminSandbox(sandboxId, controller.signal);
      if (controller.signal.aborted) return;
      setDetail(next);
      setObservedAtMs(performance.now());
    } catch (cause) {
      if (controller.signal.aborted) return;
      if (accessDenied(cause)) clearAccess();
      else setError(getErrorMessage(cause));
    } finally {
      if (!controller.signal.aborted) setLoading(false);
      if (request.current === controller) request.current = null;
    }
  }, [sandboxId, clearAccess]);

  useEffect(() => {
    void load();
    const timer = setInterval(() => {
      if (autoRefreshEnabled.current && !document.hidden) void load();
    }, REFRESH_MS);
    return () => {
      clearInterval(timer);
      request.current?.abort();
      action.current?.abort();
      request.current = null;
      action.current = null;
    };
  }, [load]);

  const sandbox = detail?.sandbox;
  const busy = pendingAction !== null;
  const actionState = sandboxActionState(detail, observedAtMs, nowMs);
  const { staleInventoryEntry, deletionComplete } = actionState;

  /** Asks for `kind` and sends it; true once a request went out, false when nothing was sent. */
  async function applyAction(kind: SandboxAction): Promise<boolean> {
    const blocked = sandboxActionBlocked(kind, actionState);
    if (!sandbox || blocked || request.current || action.current || accessRevoked.current)
      return false;
    const confirmation = actionConfirmation(kind, sandbox, actionState);
    if (confirmation !== null) {
      asking.current = true;
      const yes = await confirm(sandboxQuestion(kind, 1, confirmation));
      asking.current = false;
      if (!yes) return false;
    }
    if (performance.now() - observedAtMs > REVIEW_FRESHNESS_MS) {
      setError('Refresh details before changing this sandbox.');
      void load();
      return false;
    }
    const controller = new AbortController();
    action.current = controller;
    setLoading(false);
    setPendingAction(kind);
    setError(null);
    try {
      const next = await applySandboxAction(kind, sandbox, controller.signal, staleInventoryEntry);
      if (controller.signal.aborted) return true;
      setDetail(next);
      setObservedAtMs(performance.now());
      onChanged();
    } catch (cause) {
      if (controller.signal.aborted) return true;
      if (accessDenied(cause)) clearAccess();
      else {
        setError(getErrorMessage(cause));
        // The server may have refused newer activity than the reviewed snapshot.
        // Refresh that snapshot before another attempt.
        action.current = null;
        void load();
      }
    } finally {
      if (!controller.signal.aborted) setPendingAction(null);
      if (action.current === controller) action.current = null;
    }
    return true;
  }

  return (
    <section aria-label="Sandbox management" className="mt-6">
      {question}
      <div className="flex flex-wrap items-center justify-between gap-3 border-b border-border pb-2">
        <h3 className={SECTION_HEADING}>Sessions and controls</h3>
        <button
          type="button"
          className={BUTTON}
          disabled={loading || busy || accessRevoked.current}
          onClick={() => {
            setError(null);
            void load();
          }}
        >
          Refresh details
        </button>
      </div>
      <div className="flex flex-col gap-3 pt-3">
        {error && <Notice error>{error}</Notice>}
        {loading && !detail && (
          <LoadingLine className="text-xs">Loading sandbox details…</LoadingLine>
        )}
        {detail && sandbox && (
          <>
            <SandboxStateNotes
              sandbox={sandbox}
              observedAt={detail.observed_at}
              deletionComplete={deletionComplete}
            />
            <SandboxDeletionNotes sandbox={sandbox} deletionComplete={deletionComplete} />
            {sandbox.deletion_archive_key && <DeletionArchiveReceipt sandbox={sandbox} />}
            {detail.deletion_attempts.length > 0 && (
              <DeletionAttempts attempts={detail.deletion_attempts} />
            )}
            <SandboxMembers members={detail.members} />
            <SandboxControls
              sandbox={sandbox}
              actionState={actionState}
              pendingAction={pendingAction}
              busy={busy}
              loading={loading}
              onAction={applyAction}
            />
          </>
        )}
      </div>
    </section>
  );
}
