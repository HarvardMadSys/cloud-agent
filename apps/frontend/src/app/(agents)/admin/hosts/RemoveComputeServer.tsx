'use client';

import { useState } from 'react';

import { forgetAgentRunnerHost } from '@/lib/api/admin';
import { removeComputeServer, type ComputeAllocation } from '@/lib/api/compute';
import { APIError, getErrorMessage } from '@/lib/utils/errors';
import { SECTION_HEADING } from '@/components/ui/Section';

import { TypedConfirmation } from '../TypedConfirmation';

import { Notice } from '../console';
import { buttonClass, CHECK_ROW } from './compute-ui';
import { countOf } from '../shared';

// Refusals whose way out is elsewhere on this server: an operation to settle
// in its activity, or a resource to release first.
const SETTLE_OPERATION = new Set(['external_operation_unresolved']);
const RELEASE_FIRST = new Set(['resource_release_required', 'autoscaling_member_active']);
// Refusals a server whose machine is gone meets when its provider cannot
// confirm it, so that its release never completes. Force removal takes the
// administrator's word for it instead. For a server without a machine it gives
// up freeing what its acquisition set aside.
const FORCEABLE = new Set([
  'resource_release_required',
  'autoscaling_member_active',
  'retained_groups_present',
  'external_operation_unresolved',
]);
// A forced removal ended the server, but something still holds its records.
const ENDED_RECORDS_KEPT = 'server_ended_records_kept';

/** No resource of its provider is recorded for it, and it has no Host. */
function machineless(allocation: ComputeAllocation): boolean {
  return (
    allocation.provider_id !== 'existing_ssh' &&
    !allocation.external_id &&
    allocation.nodes.every((node) => node.hosts.length === 0)
  );
}

function forceable(allocation: ComputeAllocation, code: string): boolean {
  // All that can still hold it is the release of what its acquisition set aside.
  if (allocation.state === 'absent') return code === 'external_operation_unresolved';
  return allocation.state !== 'terminated' && FORCEABLE.has(code);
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
      if (allocation && code !== null && forceable(allocation, code)) {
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
        <ForceRemoval
          name={name}
          statement={removalStatement(allocation)}
          busy={busy}
          onForce={() => void forceRemove(allocation)}
        />
      )}
    </div>
  );
}

function removalStatement(allocation: ComputeAllocation): typeof MACHINE_GONE {
  if (!machineless(allocation)) return MACHINE_GONE;
  return allocation.state === 'absent' ? NEVER_CREATED : MAY_BE_CREATED;
}

// What the administrator states, and what that may cost.
const MACHINE_GONE = {
  consequence:
    'Only for a server whose machine is gone while its provider cannot confirm it, for example because the provider now refuses the account’s credential. Cloud Agent takes your word for it without asking the provider: it cancels the server’s waiting operations and removes its records. Nothing is released at the provider, so delete anything left there yourself.',
  warning: 'Sandboxes kept only on this machine are lost and cannot be recovered.',
  details:
    'Their chats’ queued messages fail. A sandbox with a saved checkpoint continues on another server. Refused while one of this server’s Hosts reported in the last 10 minutes.',
  confirm: 'I confirm this server’s machine is gone.',
};
// The provider confirmed nothing, or its answer to the request was lost.
const MAY_BE_CREATED = {
  consequence:
    'No machine is on record for this server, but the provider may have created one: its answer to the request can have been lost. Such a machine keeps running, and is billed, until it is deleted at the provider. Cloud Agent does not look for it or delete it. It cancels the server’s waiting operations and removes its records.',
  warning: 'A machine, a public IP address or a lease may stay at the provider.',
  details:
    'Cloud Agent keeps no record of them. Look for a machine created for this server at the provider, and delete it there yourself, with its address and its lease.',
  confirm: 'I will look for this machine at the provider and delete what I find there.',
};
const NEVER_CREATED = {
  consequence:
    'No machine was created for this server. Cloud Agent may still be freeing what its acquisition set aside at the provider, which normally takes seconds. Use this only when that does not finish, for example because the provider no longer answers. Cloud Agent then stops trying and removes the server’s records.',
  warning: 'A public IP address or a lease may stay allocated at the provider.',
  details: 'Cloud Agent keeps no record of it. Check the provider, and delete it there yourself.',
  confirm: 'I will check the provider for a public IP address or a lease left there.',
};

function ForceRemoval({
  name,
  statement,
  busy,
  onForce,
}: {
  name: string;
  statement: typeof MACHINE_GONE;
  busy: boolean;
  onForce: () => void;
}) {
  const [stated, setStated] = useState(false);
  return (
    <section aria-label="Force removal" className="space-y-3">
      <h4 className={`border-b border-border pb-2 ${SECTION_HEADING}`}>Force removal</h4>
      {/* What is given up cannot be recovered here: the statement and the server's
          name, typed out, both stand before the red button. */}
      <TypedConfirmation
        label="Force removal"
        consequence={statement.consequence}
        warning={statement.warning}
        prompt="Type the server name to confirm"
        phrase={name}
        confirm={busy ? 'Removing server…' : 'Force remove server'}
        busy={busy}
        blocked={!stated}
        onConfirm={onForce}
      >
        <p className="text-sm leading-6 text-foreground">{statement.details}</p>
        <label className={CHECK_ROW}>
          <input
            type="checkbox"
            className="mt-1"
            checked={stated}
            disabled={busy}
            onChange={(event) => setStated(event.target.checked)}
          />
          {statement.confirm}
        </label>
      </TypedConfirmation>
    </section>
  );
}
