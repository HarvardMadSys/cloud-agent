'use client';

import { Disclosure } from '@/components/ui/Disclosure';
import { Stat, StatStrip } from '@/components/ui/StatStrip';
import { useRef, useState } from 'react';

import { FormField } from '@/components/ui/FormField';
import {
  extendComputeAllocation,
  getComputeOperations,
  getRetirementImpact,
  retireComputeAllocation,
  rotateComputeAllocation,
  setComputePolicy,
  type ComputeAllocation,
  type ComputeOperation,
  type ComputeRotation,
  type RenewalPolicy,
  type RetirementImpact,
} from '@/lib/api/compute';
import { getErrorMessage } from '@/lib/utils/errors';
import { LiveText } from '@/lib/liveClock';
import { Fact, Facts } from '@/components/ui/Facts';
import { Section } from '@/components/ui/Section';

import { EMPTY_VALUE, FINE_PRINT, Notice } from '../console';
import { SUBGROUP_HEADING } from '../settings/settingRows';
import { Time } from '../shared';
import {
  buttonClass,
  CHECK_ROW,
  confirmDangerClass,
  inputClass,
  neverCreated,
  primaryClass,
  Reasons,
  remainingTime,
  WARNING_TEXT,
} from './compute-ui';
import { countOf, everyInterval } from './format';

export default function ComputeResourcePanel({
  allocation,
  onSaved,
  onOperation,
  section = 'all',
}: {
  allocation: ComputeAllocation;
  onSaved: (allocation: ComputeAllocation) => void;
  onOperation: (operation: ComputeOperation) => void;
  section?: 'all' | 'lease' | 'retire' | 'details';
}) {
  const [policy, setPolicy] = useState(allocation.policy);
  // Typed separately so commas and spaces can be entered before they parse.
  const [nodeTypes, setNodeTypes] = useState(allocation.policy.node_types.join(', '));
  const [adoptManagement, setAdoptManagement] = useState(false);
  const [revision, setRevision] = useState(allocation.revision);
  const [target, setTarget] = useState('');
  const [reason, setReason] = useState('');
  const [impact, setImpact] = useState<RetirementImpact | null>(null);
  const [busy, setBusy] = useState<string | null>(null);
  const [error, setError] = useState<string | null>(null);
  const [notice, setNotice] = useState<string | null>(null);
  const requestIds = useRef<{ extend?: string; retire?: string; rotate?: string }>({});
  const allows = (action: string) => allocation.allowed_actions.includes(action);
  const needsDeployment =
    allocation.management_mode === 'observe' && !allocation.nodes.some((node) => node.hosts.length);

  async function intent(kind: 'extend' | 'retire' | 'rotate') {
    if (busy) return;
    setBusy(kind);
    setError(null);
    const requestId = requestIds.current[kind] ?? crypto.randomUUID();
    requestIds.current[kind] = requestId;
    try {
      let result;
      if (kind === 'extend') {
        result = await extendComputeAllocation(allocation.id, {
          request_id: requestId,
          target_expires_at: new Date(target).toISOString(),
          reason,
        });
      } else if (kind === 'rotate') {
        result = await rotateComputeAllocation(allocation.id, {
          request_id: requestId,
          expected_revision: allocation.revision,
        });
      } else {
        result = await retireComputeAllocation(allocation.id, {
          request_id: requestId,
          expected_revision: impact!.revision,
        });
      }
      onOperation(result.operation);
    } catch (error) {
      try {
        const recovered = await getComputeOperations(requestId);
        const operation = recovered.operations.find((item) => item.request_id === requestId);
        if (operation) {
          onOperation(operation);
          return;
        }
      } catch {
        /* Preserve the same intent ID when the result is not yet known. */
      }
      setError(getErrorMessage(error));
    } finally {
      setBusy(null);
    }
  }

  return (
    <div className="space-y-6">
      {(section === 'all' || section === 'lease') && (
        <div>
          <StatStrip label="Lease">
            <Stat
              label={allocation.provider_id === 'existing_ssh' ? 'Lease' : 'Confirmed expiry'}
              value={<LiveText read={() => leaseValue(allocation)} />}
              note={allocation.expires_at ? <Time value={allocation.expires_at} /> : undefined}
            />
          </StatStrip>
          {allocation.rotation && <RotationSummary rotation={allocation.rotation} />}
        </div>
      )}
      {(section === 'all' || section === 'details') && (
        <Section
          level={3}
          title="Resource"
          description={
            allocation.check_interval_seconds != null && (
              <>
                Periodic provider checks: about {everyInterval(allocation.check_interval_seconds)}.
                Pending operations can delay a check.
              </>
            )
          }
        >
          <Reasons reasons={allocation.blocked_reasons} />
          {needsDeployment && (
            <p className={`mt-3 ${WARNING_TEXT}`}>
              Agent not installed. Use Add server → Connect existing with this resource ID to
              deploy.
            </p>
          )}
          <Facts>
            <Fact label="Resource ID">
              {allocation.external_id ?? <span className={EMPTY_VALUE}>Pending acquisition</span>}
            </Fact>
            <Fact label="Status">{stateWords(allocation)}</Fact>
            {allocation.sandbox_storage_path && (
              <Fact label="Sandbox storage path">{allocation.sandbox_storage_path}</Fact>
            )}
            {allocation.nodes.map((node) => (
              <Fact key={node.id} label={allocation.nodes.length > 1 ? node.name : 'Host'}>
                {node.address ? (
                  <>
                    {node.username && `${node.username}@`}
                    {node.address}
                    {node.port && node.port !== 22 ? `:${node.port}` : ''}
                  </>
                ) : (
                  node.name
                )}
                <span className="mt-0.5 block text-xs text-secondary">
                  {node.hosts.join(', ') || 'Awaiting agent'}
                </span>
              </Fact>
            ))}
            <Fact label="Last observed">
              <Time value={allocation.observed_at} fallback="Not observed" />
            </Fact>
          </Facts>
        </Section>
      )}
      {(section === 'all' || section === 'lease') && allows('policy') && (
        <form
          onSubmit={async (event) => {
            event.preventDefault();
            if (busy) return;
            setBusy('policy');
            setError(null);
            setNotice(null);
            try {
              const result = await setComputePolicy(
                allocation.id,
                policy,
                revision,
                adoptManagement ? 'manage' : undefined,
              );
              setRevision(result.allocation.revision);
              setPolicy(result.allocation.policy);
              setNodeTypes(result.allocation.policy.node_types.join(', '));
              onSaved(result.allocation);
              setNotice(
                'Policy saved. The expiry updates after the provider confirms an extension.',
              );
            } catch (error) {
              setError(getErrorMessage(error));
            } finally {
              setBusy(null);
            }
          }}
        >
          <Section level={3} title="Automatic renewal">
            {allocation.management_mode === 'observe' && (
              <label className={CHECK_ROW}>
                <input
                  type="checkbox"
                  className="mt-1"
                  checked={adoptManagement}
                  onChange={(event) => setAdoptManagement(event.target.checked)}
                />
                I authorize lifecycle management of this entire allocation and all its nodes,
                including renewal and release after dependency checks.
              </label>
            )}
            <label className={CHECK_ROW}>
              <input
                type="checkbox"
                className="mt-1"
                checked={policy.enabled}
                onChange={(event) =>
                  setPolicy({
                    ...policy,
                    enabled: event.target.checked,
                    rotation_enabled: event.target.checked && policy.rotation_enabled,
                  })
                }
              />
              Request renewal automatically
            </label>
            {(
              [
                ['renew_before_seconds', 'Request before expiry (minutes)'],
                ['extend_to_horizon_seconds', 'Extend ahead of now (minutes)'],
              ] as const
            ).map(([key, label]) => (
              <PolicyNumber
                key={key}
                field={key}
                label={label}
                policy={policy}
                onChange={setPolicy}
              />
            ))}
            <FormField layout="setting" label="Renewal reason">
              <textarea
                className={inputClass}
                required={policy.enabled}
                maxLength={2000}
                value={policy.reason}
                onChange={(event) => setPolicy({ ...policy, reason: event.target.value })}
              />
            </FormField>
            <label className={CHECK_ROW}>
              <input
                type="checkbox"
                className="mt-1"
                checked={policy.rotation_enabled}
                disabled={!policy.enabled}
                onChange={(event) =>
                  setPolicy({
                    ...policy,
                    rotation_enabled: event.target.checked,
                    renew_before_seconds: event.target.checked
                      ? Math.max(policy.renew_before_seconds, 3 * 3600)
                      : policy.renew_before_seconds,
                    extend_to_horizon_seconds: event.target.checked
                      ? Math.max(policy.extend_to_horizon_seconds, 4 * 3600)
                      : policy.extend_to_horizon_seconds,
                  })
                }
              />
              Move to a new node when renewal is refused or the node gets old
            </label>
            {policy.rotation_enabled && (
              <>
                <FormField layout="setting" label="Replace a node after (days)">
                  <input
                    className={inputClass}
                    type="number"
                    min={1}
                    max={30}
                    step={1}
                    required
                    value={policy.max_node_age_seconds / 86400}
                    onChange={(event) =>
                      setPolicy({
                        ...policy,
                        max_node_age_seconds: Number(event.target.value) * 86400,
                      })
                    }
                  />
                </FormField>
                <FormField layout="setting" label="Node types to use, newest first">
                  <input
                    className={inputClass}
                    required
                    placeholder="r6615, c6620, d6515"
                    value={nodeTypes}
                    onChange={(event) => {
                      setNodeTypes(event.target.value);
                      setPolicy({
                        ...policy,
                        node_types: event.target.value.split(/[\s,]+/).filter(Boolean),
                      });
                    }}
                  />
                </FormField>
              </>
            )}
            {policy.rotation_enabled && (
              <p className={`pb-3 ${FINE_PRINT}`}>
                Renewal is tried first. Sessions and sandboxes move together if a replacement is
                needed. New work queues while running turns finish and the server moves.
              </p>
            )}
            <fieldset className="min-w-0 border-t border-border/60">
              <legend className={`float-left w-full pb-2 ${SUBGROUP_HEADING}`}>
                Expiry timing and provider parameter
              </legend>
              <div className="clear-both">
                <PolicyNumber
                  field="stop_new_groups_before_seconds"
                  label="Stop new sandboxes before expiry (minutes)"
                  policy={policy}
                  onChange={setPolicy}
                />
                <PolicyNumber
                  field="stop_claims_before_seconds"
                  label="Stop all new turns before expiry (minutes)"
                  policy={policy}
                  onChange={setPolicy}
                />
                {!policy.rotation_enabled && (
                  <FormField
                    layout="setting"
                    label="Move sandboxes to other servers before expiry (minutes, 0 = never)"
                  >
                    <input
                      className={inputClass}
                      type="number"
                      min={0}
                      step={1}
                      required
                      value={policy.move_out_before_seconds / 60}
                      onChange={(event) =>
                        setPolicy({
                          ...policy,
                          move_out_before_seconds: Number(event.target.value) * 60,
                        })
                      }
                    />
                  </FormField>
                )}
                <FormField layout="setting" label="Node type parameter of the provider profile">
                  <input
                    className={inputClass}
                    required
                    value={policy.node_type_binding}
                    onChange={(event) =>
                      setPolicy({ ...policy, node_type_binding: event.target.value })
                    }
                  />
                </FormField>
              </div>
              <p className={FINE_PRINT}>
                Renewal starts before sandbox admission closes. The extension horizon must exceed
                the renewal lead time.
              </p>
            </fieldset>
            {allocation.policy.enabled && !policy.enabled && (
              <p className="mt-3 text-xs leading-5 text-status-warning">
                Requests already submitted will still complete.
              </p>
            )}
            {revision !== allocation.revision && (
              <div className={`mt-3 space-y-2 ${WARNING_TEXT}`}>
                <p>The resource changed since this form was opened. Your edits are preserved.</p>
                <button
                  type="button"
                  className={buttonClass}
                  onClick={() => {
                    setRevision(allocation.revision);
                    setPolicy(allocation.policy);
                    setNodeTypes(allocation.policy.node_types.join(', '));
                    setError(null);
                  }}
                >
                  Discard edits and load current policy
                </button>
              </div>
            )}
            <div className="mt-4 flex justify-end">
              <button className={primaryClass} disabled={busy !== null} type="submit">
                Save renewal policy
              </button>
            </div>
          </Section>
        </form>
      )}

      {(section === 'all' || section === 'lease') && allows('extend') && (
        <Disclosure
          className="border-t border-border pt-3"
          summary="Extend now"
          summaryClassName="text-sm font-medium"
        >
          <form
            className="mt-2"
            onSubmit={(event) => {
              event.preventDefault();
              void intent('extend');
            }}
          >
            <FormField layout="setting" label="Requested expiry (your local time)">
              <input
                className={inputClass}
                type="datetime-local"
                required
                value={target}
                onChange={(event) => {
                  setTarget(event.target.value);
                  delete requestIds.current.extend;
                }}
              />
            </FormField>
            <FormField layout="setting" label="Extension reason">
              <textarea
                className={inputClass}
                maxLength={2000}
                required
                value={reason}
                onChange={(event) => {
                  setReason(event.target.value);
                  delete requestIds.current.extend;
                }}
              />
            </FormField>
            <div className="mt-3 flex justify-end">
              <button className={buttonClass} type="submit" disabled={busy !== null}>
                Request extension
              </button>
            </div>
          </form>
        </Disclosure>
      )}

      {(section === 'all' || section === 'lease') && allows('rotate') && (
        <Disclosure
          className="border-t border-border pt-3"
          summary="Replace node now"
          summaryClassName="text-sm font-medium"
        >
          <div className="mt-3 space-y-3">
            <p className="text-sm leading-6 text-secondary">
              Moves this server’s Host, with every session and sandbox, to a newly allocated node of
              the first available type, then releases this node. New work queues while running turns
              finish and the server moves.
            </p>
            <button
              type="button"
              className={buttonClass}
              disabled={busy !== null}
              onClick={() => void intent('rotate')}
            >
              Start replacement
            </button>
          </div>
        </Disclosure>
      )}

      {(section === 'all' || section === 'retire') && allows('retire') && (
        <Disclosure
          open={section === 'retire'}
          className="border-t border-border pt-3"
          summary={
            allocation.provider_id === 'existing_ssh'
              ? 'Disconnect server'
              : 'Release cloud resource'
          }
          danger
          summaryClassName="text-sm font-medium"
        >
          <div className="mt-3 space-y-3">
            <p className="text-sm leading-6 text-secondary">
              {allocation.provider_id === 'existing_ssh'
                ? 'Disconnects this server. The machine is not deleted.'
                : 'Releases the entire cloud resource and every node in it.'}{' '}
              Existing sandboxes must be cleared first.
            </p>
            <BlockedMove rotation={allocation.rotation} />
            <button
              type="button"
              className={buttonClass}
              disabled={busy !== null}
              onClick={async () => {
                setBusy('preview');
                setError(null);
                try {
                  setImpact(await getRetirementImpact(allocation.id));
                  delete requestIds.current.retire;
                } catch (error) {
                  setError(getErrorMessage(error));
                } finally {
                  setBusy(null);
                }
              }}
            >
              Preview retirement impact
            </button>
            {impact && (
              <div className="space-y-2 border-t border-border/60 pt-3 text-sm leading-6 text-foreground">
                <p>
                  {countOf(impact.nodes.length, 'node', 'nodes')} ·{' '}
                  {countOf(impact.hosts.length, 'Host environment', 'Host environments')}
                </p>
                <p>
                  {countOf(impact.active_attempts, 'running attempt', 'running attempts')} ·{' '}
                  {countOf(
                    impact.retained_groups,
                    'retained sandbox group',
                    'retained sandbox groups',
                  )}
                </p>
                <p>Affected Hosts: {impact.hosts.join(', ') || 'None registered'}</p>
                {impact.global_active_host && (
                  <p>Global sandbox location refers to {impact.global_active_host}.</p>
                )}
                <Reasons reasons={impact.blocked_reasons} />
                <p>
                  Admission closes when retirement starts. The server rechecks dependencies before
                  release.
                </p>
                <button
                  className={confirmDangerClass}
                  type="button"
                  disabled={busy !== null || !impact.allowed_actions.includes('retire')}
                  onClick={() => void intent('retire')}
                >
                  Start retirement for entire resource
                </button>
              </div>
            )}
          </div>
        </Disclosure>
      )}
      {notice && (
        <p role="status" className="text-sm leading-6 text-secondary">
          {notice}
        </p>
      )}
      <Notice error className="my-3">
        {error}
      </Notice>
    </div>
  );
}

/** How long the lease still runs, or that there is none to speak of. */
function leaseValue(allocation: ComputeAllocation): string {
  if (allocation.expires_at) return remainingTime(allocation.expires_at);
  return allocation.provider_id === 'existing_ssh' ? 'Not managed' : 'Not reported';
}

/** The resource's state as its provider reports it. */
function stateWords(allocation: ComputeAllocation): string {
  if (allocation.state !== 'absent') return allocation.state;
  return neverCreated(allocation) ? 'Not created' : 'Deregistered (machine still exists)';
}

const ROTATION_STATES: Record<string, string> = {
  pending: 'queued',
  running: 'in progress',
  waiting: 'in progress',
  blocked: 'needs attention',
  unknown: 'needs attention',
  failed: 'failed',
  succeeded: 'completed',
  cancelled: 'cancelled',
};

/** What becomes of a blocked move when its old server is released. */
function BlockedMove({ rotation }: { rotation?: ComputeRotation }) {
  if (rotation?.last?.state !== 'blocked') return null;
  return (
    <p className="text-sm leading-6 text-secondary">
      The move of this server’s Host to a replacement node is blocked. Retry the move first if you
      can. Once the release has started on this node, it cannot be taken back, and the move can no
      longer be retried. When the release has finished, cancel the move in Activity: the replacement
      then stays as a server of its own. The move may have stopped Docker on this node. The release
      then waits until you start Docker there. It needs an empty node, so save the files you need
      and remove the sandboxes.
    </p>
  );
}

function RotationSummary({ rotation }: { rotation: ComputeRotation }) {
  const { last } = rotation;
  if (!rotation.enabled && !last) return null;
  return (
    <div className="mt-3 space-y-0.5 text-sm leading-6 text-secondary">
      {rotation.enabled && rotation.decide_at && (
        <p>
          Renewed or moved to a new node from <Time value={rotation.decide_at} />
        </p>
      )}
      {rotation.enabled && rotation.replace_after && (
        <p>
          Moved to a new node after <Time value={rotation.replace_after} />
        </p>
      )}
      {last && (
        <p>
          Last move {ROTATION_STATES[last.state] ?? last.state}
          {last.message ? ` · ${last.message}` : ''}
        </p>
      )}
    </div>
  );
}

function PolicyNumber({
  field,
  label,
  policy,
  onChange,
}: {
  field:
    | 'renew_before_seconds'
    | 'extend_to_horizon_seconds'
    | 'stop_new_groups_before_seconds'
    | 'stop_claims_before_seconds';
  label: string;
  policy: RenewalPolicy;
  onChange: (policy: RenewalPolicy) => void;
}) {
  return (
    <FormField layout="setting" label={label}>
      <input
        className={inputClass}
        type="number"
        min={0}
        step={1}
        required
        value={policy[field] / 60}
        onChange={(event) => onChange({ ...policy, [field]: Number(event.target.value) * 60 })}
      />
    </FormField>
  );
}
