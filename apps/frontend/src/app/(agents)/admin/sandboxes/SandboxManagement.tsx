'use client';

import { useCallback, useEffect, useRef, useState } from 'react';

import { getAdminSandbox, type AdminSandboxDetail } from '@/lib/api/adminSandboxes';
import { getErrorMessage } from '@/lib/utils/errors';

import { accessDenied, BUTTON, ErrorNotice } from '../shared';

import {
  DeletionArchiveReceipt,
  DeletionAttempts,
  SandboxDeletionNotes,
} from './SandboxDeletionNotes';
import { SandboxMembers } from './SandboxMembers';
import { SandboxStateNotes } from './SandboxStateNotes';
import {
  applySandboxAction,
  discardHint,
  REVIEW_FRESHNESS_MS,
  sandboxActionBlocked,
  sandboxActionState,
  type SandboxAction,
} from './sandboxActions';
import { actionConfirmation, deletedRemains } from './sandboxConfirmations';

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
    if (accessRevoked.current || request.current || action.current) return;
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
  const {
    stopBlocked,
    inventoryBlocked,
    deleteBlocked,
    discardBlocked,
    controlsBlocked,
    forceDelete,
    staleInventoryEntry,
    deletionComplete,
    deletionRetryExhausted,
  } = actionState;
  const discardText = discardHint(sandbox, deleteBlocked, discardBlocked);

  async function applyAction(kind: SandboxAction) {
    const blocked = sandboxActionBlocked(kind, actionState);
    if (!sandbox || blocked || request.current || action.current || accessRevoked.current) return;
    const confirmation = actionConfirmation(kind, sandbox, actionState);
    if (confirmation !== null && !window.confirm(confirmation)) return;
    if (performance.now() - observedAtMs > REVIEW_FRESHNESS_MS) {
      setError('Refresh details before changing this sandbox.');
      void load();
      return;
    }
    const controller = new AbortController();
    action.current = controller;
    setLoading(false);
    setPendingAction(kind);
    setError(null);
    try {
      const next = await applySandboxAction(kind, sandbox, controller.signal, staleInventoryEntry);
      if (controller.signal.aborted) return;
      setDetail(next);
      setObservedAtMs(performance.now());
      onChanged();
    } catch (cause) {
      if (controller.signal.aborted) return;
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
  }

  return (
    <section
      aria-label="Sandbox management"
      className="mt-5 border-t border-gray-200 pt-4 dark:border-white/10"
    >
      <div className="flex flex-wrap items-center justify-between gap-3">
        <h3 className="text-sm font-semibold text-gray-900 dark:text-gray-100">
          Sessions and controls
        </h3>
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
      {error && <ErrorNotice>{error}</ErrorNotice>}
      {loading && !detail && (
        <p role="status" className="mt-3 text-xs text-gray-500 dark:text-gray-400">
          Loading sandbox details…
        </p>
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
          {controlsBlocked && (
            <p className="mt-3 text-xs text-gray-500 dark:text-gray-400">{controlsBlocked}</p>
          )}
          <div className="mt-4 flex flex-wrap items-center gap-3">
            <button
              type="button"
              className={BUTTON}
              disabled={busy || loading || stopBlocked !== null}
              onClick={() => void applyAction('stop')}
            >
              {pendingAction === 'stop' ? 'Requesting stop…' : 'Stop idle sandbox'}
            </button>
            {!controlsBlocked && (
              <p className="text-xs text-gray-500 dark:text-gray-400">
                {stopBlocked ??
                  `Affects all ${sandbox.member_count} member sessions. The server checks that the sandbox is still idle.`}
              </p>
            )}
          </div>
          <div className="mt-3 flex flex-wrap items-center gap-3">
            <button
              type="button"
              className={BUTTON}
              disabled={busy || loading || inventoryBlocked !== null}
              onClick={() => void applyAction(sandbox.archived_at ? 'restore' : 'archive')}
            >
              {pendingAction === 'archive'
                ? 'Removing…'
                : pendingAction === 'restore'
                  ? 'Restoring…'
                  : sandbox.archived_at
                    ? 'Restore to inventory'
                    : staleInventoryEntry
                      ? 'Remove stale entry'
                      : 'Remove from inventory'}
            </button>
            {!controlsBlocked && (
              <p className="text-xs text-gray-500 dark:text-gray-400">
                {inventoryBlocked ??
                  (sandbox.archived_at
                    ? 'Makes this sandbox visible in the admin inventory again.'
                    : deletionComplete
                      ? `Hides this deleted sandbox. ${deletedRemains(sandbox)}`
                      : staleInventoryEntry
                        ? 'Removes only the offline host’s inventory entry. Retained containers and files are not deleted; chat history and recorded native state remain. If the host reports it running or new work resumes, the entry returns.'
                        : 'Hides this stopped sandbox. Workspace files, native sessions, and chat history are retained.')}
              </p>
            )}
          </div>
          <div className="mt-4 flex flex-wrap items-center gap-3 border-t border-gray-200 pt-4 dark:border-white/10">
            <button
              type="button"
              className={`${BUTTON} text-red-700 dark:text-red-400`}
              disabled={busy || loading || deleteBlocked !== null}
              onClick={() => void applyAction('delete')}
            >
              {pendingAction === 'delete'
                ? forceDelete
                  ? 'Verifying stopped state…'
                  : 'Requesting deletion…'
                : deletionRetryExhausted
                  ? 'Resume deletion'
                  : forceDelete
                    ? 'Verify stopped and force delete'
                    : 'Archive to S3 and delete'}
            </button>
            {!controlsBlocked && (forceDelete || deleteBlocked !== stopBlocked) && (
              <p className="text-xs text-gray-500 dark:text-gray-400">
                {deleteBlocked ??
                  (forceDelete
                    ? 'Asks the server to verify that this exact container is already stopped or dead, and idle. It will not stop a running container, and S3 archival is still required before deletion.'
                    : 'Uploads and verifies files and native session history in S3 before deleting the retained container. Live native resume will no longer be available.')}
              </p>
            )}
          </div>
          <div className="mt-3 flex flex-wrap items-center gap-3">
            <button
              type="button"
              className={`${BUTTON} text-red-700 dark:text-red-400`}
              disabled={busy || loading || discardBlocked !== null || deletionRetryExhausted}
              onClick={() => void applyAction('discard')}
            >
              {pendingAction === 'discard' ? 'Requesting deletion…' : 'Delete without archive'}
            </button>
            {!controlsBlocked && discardText !== null && (
              <p className="text-xs text-gray-500 dark:text-gray-400">{discardText}</p>
            )}
          </div>
        </>
      )}
    </section>
  );
}
