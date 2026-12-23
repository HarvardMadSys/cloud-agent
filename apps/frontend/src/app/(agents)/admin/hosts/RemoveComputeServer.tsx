'use client';

import { useState } from 'react';

import { forgetAgentRunnerHost } from '@/lib/api/admin';
import { removeComputeServer, type ComputeAllocation } from '@/lib/api/compute';
import { APIError, getErrorMessage } from '@/lib/utils/errors';
import { SECTION_HEADING } from '@/components/ui/Section';

import { TypedConfirmation } from '../TypedConfirmation';

import { Notice } from '../console';
import { buttonClass, CHECK_ROW } from './compute-ui';
import { countOf } from './format';

// Refusals whose way out is elsewhere on this server: an operation to settle
// in its activity, or a resource to release first.
const SETTLE_OPERATION = new Set(['external_operation_unresolved']);
const RELEASE_FIRST = new Set(['resource_release_required', 'autoscaling_member_active']);
// Refusals a server whose machine is gone meets when its provider cannot
// confirm it, so that its release never completes. Force removal takes the
// administrator's word for it instead.
const FORCEABLE = new Set([
  'resource_release_required',
  'autoscaling_member_active',
  'retained_groups_present',
  'external_operation_unresolved',
]);
// A forced removal ended the server, but something still holds its records.
const ENDED_RECORDS_KEPT = 'server_ended_records_kept';

function ended(allocation: ComputeAllocation): boolean {
  return allocation.state === 'terminated' || allocation.state === 'absent';
}

export default function RemoveComputeServer({
  name,
  allocation,
  hosts = [],
  onRemoved,
  onPartialRemoval,
  onCancel,
  onShowActivity,
  release,
}: {
  name: string;
  allocation?: ComputeAllocation;
  hosts?: string[];
  onRemoved: () => void;
  onPartialRemoval: () => void;
  onCancel: () => void;
  onShowActivity?: () => void;
  release?: { label: string; onSelect: () => void };
}) {
  const [confirmed, setConfirmed] = useState(false);
  const [busy, setBusy] = useState(false);
  const [error, setError] = useState<string | null>(null);
  const [refusal, setRefusal] = useState<string | null>(null);
  const [remainingHosts, setRemainingHosts] = useState([...new Set(hosts)]);
  const [forceOffered, setForceOffered] = useState(false);

  async function remove() {
    if (busy || !confirmed) return;
    setBusy(true);
    setError(null);
    setRefusal(null);
    let removedHosts = 0;
    try {
      if (allocation) {
        await removeComputeServer(allocation.id, allocation.revision);
      } else {
        // Keep successful deletions out of a retry when a grouped enrollment
        // still has dependencies. Each Host endpoint enforces its own guards.
        for (const host of remainingHosts) {
          await forgetAgentRunnerHost(host);
          removedHosts += 1;
          setRemainingHosts((current) => current.filter((item) => item !== host));
        }
      }
      onRemoved();
    } catch (error) {
      if (removedHosts > 0) onPartialRemoval();
      setError(
        `${removedHosts > 0 ? `${countOf(removedHosts, 'host record', 'host records')} removed. Remaining records: ` : ''}${getErrorMessage(error)}`,
      );
      const code = error instanceof APIError ? error.code : null;
      setRefusal(code);
      if (allocation && !ended(allocation) && code !== null && FORCEABLE.has(code)) {
        setForceOffered(true);
      }
    } finally {
      setBusy(false);
    }
  }

  async function forceRemove(server: ComputeAllocation) {
    if (busy) return;
    setBusy(true);
    setError(null);
    setRefusal(null);
    try {
      await removeComputeServer(server.id, server.revision, { force: true });
      onRemoved();
    } catch (error) {
      const code = error instanceof APIError ? error.code : null;
      if (code === ENDED_RECORDS_KEPT) {
        // The server is recorded as gone now; only an ordinary removal is left.
        setForceOffered(false);
        onPartialRemoval();
      }
      setError(getErrorMessage(error));
      setRefusal(code);
    } finally {
      setBusy(false);
    }
  }

  return (
    <div className="space-y-4">
      <h3 className={`border-b border-border pb-2 ${SECTION_HEADING}`}>Remove server</h3>
      {/* The records are gone for good: the box and the server's name, typed
          out, both stand before the red button. */}
      <TypedConfirmation
        label="Remove server"
        consequence={
          <>
            Permanently remove <strong>{name}</strong> from the inventory and delete its{' '}
            {allocation ? 'resource, node and Host records' : 'Host records'}, server settings,
            observations and activity history. This cannot be undone.
          </>
        }
        warning="The removed records cannot be recovered."
        prompt="Type the server name to confirm"
        phrase={name}
        confirm={busy ? 'Removing server…' : 'Permanently remove server'}
        cancel="Cancel"
        busy={busy}
        blocked={!confirmed}
        onConfirm={() => void remove()}
        onCancel={onCancel}
      >
        <p className="text-sm leading-6 text-foreground">
          {allocation
            ? allocation.provider_id === 'existing_ssh'
              ? 'Disable or disconnect this server first. Its machine and files remain intact.'
              : 'Release this cloud resource first, unless acquisition failed before a resource was created.'
            : 'Stop the host agent first. Its machine and files remain intact.'}{' '}
          Delete retained sandboxes and clear running work and placement references before removing
          the records.
        </p>
        <p className="text-sm text-secondary">
          Shared credentials, server setup, user conversations and run history remain available.
        </p>
        <label className={CHECK_ROW}>
          <input
            type="checkbox"
            className="mt-1"
            checked={confirmed}
            disabled={busy}
            onChange={(event) => setConfirmed(event.target.checked)}
          />
          I confirm permanent removal of this server and its management records.
        </label>
      </TypedConfirmation>
      <Notice error className="my-3">
        {error}
      </Notice>
      {refusal !== null && SETTLE_OPERATION.has(refusal) && onShowActivity && (
        <button type="button" className={buttonClass} onClick={onShowActivity}>
          Open activity
        </button>
      )}
      {refusal !== null && RELEASE_FIRST.has(refusal) && release && (
        <button type="button" className={buttonClass} onClick={release.onSelect}>
          {release.label}
        </button>
      )}
      {forceOffered && allocation && (
        <ForceRemoval name={name} busy={busy} onForce={() => void forceRemove(allocation)} />
      )}
    </div>
  );
}

function ForceRemoval({
  name,
  busy,
  onForce,
}: {
  name: string;
  busy: boolean;
  onForce: () => void;
}) {
  const [goneConfirmed, setGoneConfirmed] = useState(false);
  return (
    <section aria-label="Force removal" className="space-y-3">
      <h4 className={`border-b border-border pb-2 ${SECTION_HEADING}`}>Force removal</h4>
      {/* Sandboxes only this machine held are lost: the statement that it is
          gone and the server's name, typed out, both stand before the red button. */}
      <TypedConfirmation
        label="Force removal"
        consequence="Only for a server whose machine is gone while its provider cannot confirm it, for example because the provider now refuses the account’s credential. Cloud Agent takes your word for it without asking the provider: it cancels the server’s waiting operations and removes its records. Nothing is released at the provider, so delete anything left there yourself."
        warning="Sandboxes kept only on this machine are lost and cannot be recovered."
        prompt="Type the server name to confirm"
        phrase={name}
        confirm={busy ? 'Removing server…' : 'Force remove server'}
        busy={busy}
        blocked={!goneConfirmed}
        onConfirm={onForce}
      >
        <p className="text-sm leading-6 text-foreground">
          Their chats’ queued messages fail. A sandbox with a saved checkpoint continues on another
          server. Refused while one of this server’s Hosts reported in the last 10 minutes.
        </p>
        <label className={CHECK_ROW}>
          <input
            type="checkbox"
            className="mt-1"
            checked={goneConfirmed}
            disabled={busy}
            onChange={(event) => setGoneConfirmed(event.target.checked)}
          />
          I confirm this server’s machine is gone.
        </label>
      </TypedConfirmation>
    </section>
  );
}
