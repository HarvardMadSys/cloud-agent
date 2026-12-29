'use client';

import { Disclosure } from '@/components/ui/Disclosure';
import { Stat, StatStrip } from '@/components/ui/StatStrip';
import { useState } from 'react';

import { FormField } from '@/components/ui/FormField';
import {
  extendComputeAllocation,
  rotateComputeAllocation,
  setComputePolicy,
  type ComputeAllocation,
  type ComputeOperation,
  type ComputeRotation,
  type RenewalPolicy,
} from '@/lib/api/compute';
import { LiveText } from '@/lib/liveClock';
import { useAction } from '@/lib/useAction';
import { Fact, Facts } from '@/components/ui/Facts';
import { Section } from '@/components/ui/Section';

import { CheckRow, EMPTY_VALUE, Notice } from '../console';
import { SUBGROUP_HEADING } from '../settings/settingRows';
import { leaseLeft } from '../overview/present';
import { Time } from '../shared';
import {
  buttonClass,
  CHECK_ROW,
  inputClass,
  neverCreated,
  primaryClass,
  Reasons,
  WARNING_TEXT,
} from './compute-ui';
import { everyInterval } from './format';
import { useComputeIntent } from './useComputeIntent';

export default function ComputeResourcePanel({
  allocation,
  onSaved,
  onOperation,
  section,
  source,
}: {
  allocation: ComputeAllocation;
  onSaved: (allocation: ComputeAllocation) => void;
  onOperation: (operation: ComputeOperation) => void;
  section: 'lease' | 'details';
  /** Its provider's name; without one, the provider's ID. */
  source?: string;
}) {
  const [policy, setPolicy] = useState(allocation.policy);
  // Typed separately so commas and spaces can be entered before they parse.
  const [nodeTypes, setNodeTypes] = useState(allocation.policy.node_types.join(', '));
  const [adoptManagement, setAdoptManagement] = useState(false);
  const [revision, setRevision] = useState(allocation.revision);
  const [target, setTarget] = useState('');
  const [reason, setReason] = useState('');
  const { busy, error, run, clear } = useAction();
  const [notice, setNotice] = useState<string | null>(null);
  const { intend, forgetIntent } = useComputeIntent(onOperation);
  const allows = (action: ComputeAllocation['allowed_actions'][number]) =>
    allocation.allowed_actions.includes(action);
  const needsDeployment =
    allocation.management_mode === 'observe' && !allocation.nodes.some((node) => node.hosts.length);

  async function savePolicy() {
    setNotice(null);
    const { allocation: saved } = await setComputePolicy(
      allocation.id,
      policy,
      revision,
      adoptManagement ? 'manage' : undefined,
    );
    setRevision(saved.revision);
    setPolicy(saved.policy);
    setNodeTypes(saved.policy.node_types.join(', '));
    onSaved(saved);
    setNotice('Policy saved. The expiry updates after the provider confirms an extension.');
  }

  return (
    <div className="space-y-6">
      {section === 'lease' && (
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
      {section === 'details' && (
        <Section
          title="Resource"
          about={
            allocation.check_interval_seconds != null &&
            `Read from the provider about ${everyInterval(allocation.check_interval_seconds)}. A pending operation can delay it.`
          }
        >
          <Reasons reasons={allocation.blocked_reasons} />
          {needsDeployment && (
            <p className={`mt-3 ${WARNING_TEXT}`}>
              Agent not installed. Use Add server → Connect existing with this resource ID to
              deploy.
            </p>
          )}
          <Facts look="columns">
            <Fact label="Source">
              {allocation.provider_id === 'existing_ssh'
                ? 'SSH'
                : (source ?? allocation.provider_id)}
            </Fact>
            {allocation.expires_at && (
              <Fact label="Lease ends">
                <Time value={allocation.expires_at} />
              </Fact>
            )}
            <Fact label="Resource ID">
              {allocation.external_id ?? <span className={EMPTY_VALUE}>Pending acquisition</span>}
            </Fact>
            <Fact label="Status">{stateWords(allocation)}</Fact>
            {allocation.sandbox_storage_path && (
              <Fact label="Sandbox storage path">{allocation.sandbox_storage_path}</Fact>
            )}
            {allocation.nodes.map((node) => (
              <Fact key={node.id} label={allocation.nodes.length > 1 ? node.name : 'Address'}>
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
      {section === 'lease' && allows('policy') && (
        <form
          onSubmit={(event) => {
            event.preventDefault();
            void run(savePolicy);
          }}
        >
          <Section title="Automatic renewal">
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
                ['renew_before_seconds', 'Request before expiry (minutes)', undefined],
                [
                  'extend_to_horizon_seconds',
                  'Extend ahead of now (minutes)',
                  'More than Request before expiry.',
                ],
              ] as const
            ).map(([key, label, hint]) => (
              <PolicyNumber
                key={key}
                field={key}
                label={label}
                hint={hint}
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
            <CheckRow
              label="Replace the server when renewal is refused or it gets old"
              about="Renewal is tried first. Tasks and sandboxes move together, and new turns wait until running ones finish and the server has moved."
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
            {policy.rotation_enabled && (
              <>
                <FormField layout="setting" label="Replace the server after (days)">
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
            <fieldset className="min-w-0 border-t border-border/60">
              <legend className={`float-left w-full pb-2 ${SUBGROUP_HEADING}`}>
                Expiry timing and provider parameter
              </legend>
              <div className="clear-both">
                <PolicyNumber
                  field="stop_new_groups_before_seconds"
                  label="Stop new sandboxes before expiry (minutes)"
                  hint="Less than Request before expiry."
                  policy={policy}
                  onChange={setPolicy}
                />
                <PolicyNumber
                  field="stop_claims_before_seconds"
                  label="Stop all new turns before expiry (minutes)"
                  hint="No more than Stop new sandboxes before expiry."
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
                    clear();
                  }}
                >
                  Discard edits and load current policy
                </button>
              </div>
            )}
            <div className="mt-4 flex justify-end">
              <button
                className={`${primaryClass} ui-button-held`}
                aria-disabled={busy}
                aria-busy={busy}
                type="submit"
              >
                Save renewal policy
              </button>
            </div>
          </Section>
        </form>
      )}

      {section === 'lease' && allows('extend') && (
        <Disclosure
          className="border-t border-border pt-3"
          summary="Extend now"
          summaryClassName="text-sm font-medium"
        >
          <form
            className="mt-2"
            onSubmit={(event) => {
              event.preventDefault();
              void run(() =>
                intend('extend', (requestId) =>
                  extendComputeAllocation(allocation.id, {
                    request_id: requestId,
                    target_expires_at: new Date(target).toISOString(),
                    reason,
                  }),
                ),
              );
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
                  forgetIntent('extend');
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
                  forgetIntent('extend');
                }}
              />
            </FormField>
            <div className="mt-3 flex justify-end">
              <button
                className={`${buttonClass} ui-button-held`}
                type="submit"
                aria-disabled={busy}
              >
                Request extension
              </button>
            </div>
          </form>
        </Disclosure>
      )}

      {section === 'lease' && allows('rotate') && (
        <Disclosure
          className="border-t border-border pt-3"
          summary="Replace server"
          summaryClassName="text-sm font-medium"
        >
          <div className="mt-3 space-y-3">
            <p className="text-sm leading-6 text-secondary">
              Moves every task and sandbox to a new node of the first available type, then releases
              this one. New turns wait until the server has moved.
            </p>
            <button
              type="button"
              className={`${buttonClass} ui-button-held`}
              aria-disabled={busy}
              onClick={() =>
                void run(() =>
                  intend('rotate', (requestId) =>
                    rotateComputeAllocation(allocation.id, {
                      request_id: requestId,
                      expected_revision: allocation.revision,
                    }),
                  ),
                )
              }
            >
              Start replacement
            </button>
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
  if (allocation.expires_at) return leaseLeft(allocation.expires_at, Date.now());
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
function RotationSummary({ rotation }: { rotation: ComputeRotation }) {
  const { last } = rotation;
  if (!rotation.enabled && !last) return null;
  return (
    <div className="mt-3 space-y-0.5 text-sm leading-6 text-secondary">
      {rotation.enabled && rotation.decide_at && (
        <p>
          Renewed or replaced from <Time value={rotation.decide_at} />
        </p>
      )}
      {rotation.enabled && rotation.replace_after && (
        <p>
          Replaced after <Time value={rotation.replace_after} />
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
  hint,
  policy,
  onChange,
}: {
  field:
    | 'renew_before_seconds'
    | 'extend_to_horizon_seconds'
    | 'stop_new_groups_before_seconds'
    | 'stop_claims_before_seconds';
  label: string;
  hint?: string;
  policy: RenewalPolicy;
  onChange: (policy: RenewalPolicy) => void;
}) {
  return (
    <FormField layout="setting" label={label} hint={hint}>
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
