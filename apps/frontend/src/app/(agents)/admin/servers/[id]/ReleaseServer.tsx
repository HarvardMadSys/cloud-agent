import { useCallback, useEffect, useState } from 'react';

import { Callout } from '@/components/ui/Callout';
import { DialogFrame } from '@/components/ui/DialogFrame';
import {
  getRetirementImpact,
  retireComputeAllocation,
  type ComputeAllocation,
  type ComputeOperation,
  type RetirementImpact,
} from '@/lib/api/compute';
import { useAction } from '@/lib/useAction';
import { APIError } from '@/lib/utils/errors';

import { useComputeIntent } from '../../hosts/useComputeIntent';
import { NameDialog } from './NameDialog';
import { moveHoldsRelease } from './ServerHead';
import { onIt, ServerFacts } from './ServerFacts';

interface ReleaseProps {
  allocation: ComputeAllocation;
  /** Its provider's name. */
  source: string;
  /** How many sandboxes are on it, and turns, until the release itself was asked. */
  sandboxes: number | null;
  turns: number;
  onOperation: (operation: ComputeOperation) => void;
  onHistory: () => void;
  onClose: () => void;
}

/** Asks before a server goes back to where it came from. */
export function ReleaseServer(props: ReleaseProps) {
  const { allocation, onHistory, onClose } = props;
  if (allocation.allowed_actions.includes('retire') || !moveHoldsRelease(allocation))
    return <Release {...props} />;
  return (
    <DialogFrame
      size="lg"
      title={`Release ${allocation.name}`}
      closeLabel="Close"
      onClose={onClose}
      lang="en"
      footer={
        <button type="button" className="ui-button ui-button-secondary" onClick={onHistory}>
          Open history
        </button>
      }
    >
      <p className="text-sm leading-6 text-secondary">
        This server cannot be released while its move to a replacement is blocked. Retry or cancel
        the move in History first. If the replacement’s creation is not confirmed, resolve that
        before you cancel.
      </p>
    </DialogFrame>
  );
}

// What the release waits for that its facts do not show. The rest it reads anew itself.
const WAITS: Record<string, string> = {
  unmanaged_scope: 'Not everything of this server is managed here.',
  deployment_drain_active: 'A deployment is updating it.',
  workspace_operations_present: 'A file operation in one of its sandboxes has not ended.',
  forks_present: 'A Fork from one of its sandboxes has not ended.',
};

function Release({
  allocation,
  source,
  sandboxes,
  turns,
  onOperation,
  onHistory,
  onClose,
}: ReleaseProps) {
  const { id, name } = allocation;
  const [impact, setImpact] = useState<RetirementImpact | null>(null);
  const reading = useAction();
  const release = useAction();
  const { intend, forgetIntent } = useComputeIntent(onOperation);
  const { run: runRead } = reading;
  const read = useCallback(
    () => runRead(async () => setImpact(await getRetirementImpact(id))),
    [id, runRead],
  );
  useEffect(() => void read(), [read]);

  const refused = impact !== null && !impact.allowed_actions.includes('retire');
  const error = reading.error ?? release.error;

  return (
    <NameDialog
      title={`Release ${name}?`}
      name={name}
      confirm="Release"
      busy={release.busy !== false}
      blocked={impact === null || refused}
      onConfirm={() =>
        void release.run(async () => {
          try {
            await intend('retire', (requestId) =>
              retireComputeAllocation(id, {
                request_id: requestId,
                expected_revision: impact!.revision,
              }),
            );
          } catch (cause) {
            if (cause instanceof APIError && cause.code === 'revision_conflict') {
              forgetIntent('retire');
              void read();
            }
            throw cause;
          }
        })
      }
      onClose={onClose}
      after={
        <>
          {refused && (
            <Callout role="alert" className="space-y-2 text-sm leading-6">
              <p>It cannot be released now. History has what was asked of it last.</p>
              <button type="button" className="ui-button ui-button-secondary" onClick={onHistory}>
                Open history
              </button>
            </Callout>
          )}
          {error && (
            <Callout role="alert" className="space-y-2 text-sm leading-6">
              <p>{error}</p>
              {reading.error && (
                <button
                  type="button"
                  className="ui-button ui-button-secondary"
                  onClick={() => void read()}
                >
                  Retry
                </button>
              )}
            </Callout>
          )}
        </>
      }
    >
      <WhatFollows {...{ allocation, source, impact, sandboxes, turns }} />
    </NameDialog>
  );
}

/** What is on the server, and what the release waits for. */
function WhatFollows({
  allocation,
  source,
  impact,
  sandboxes,
  turns,
}: Pick<ReleaseProps, 'allocation' | 'source' | 'sandboxes' | 'turns'> & {
  impact: RetirementImpact | null;
}) {
  const onServer = impact ? impact.retained_groups : sandboxes;
  const waits = (impact?.blocked_reasons ?? []).flatMap(({ code }) => WAITS[code] ?? []);
  return (
    <>
      <p>
        {allocation.provider_id === 'existing_ssh'
          ? 'Cloud Agent stops using it. The machine is not deleted.'
          : `It goes back to ${source}.`}{' '}
        It takes no new sandboxes once this starts.
      </p>
      <ServerFacts
        nodes={(impact ?? allocation).nodes.length}
        hosts={impact?.hosts ?? allocation.nodes.flatMap((node) => node.hosts)}
        sandboxes={onIt(onServer, 'have to go first')}
        turns={onIt(impact?.active_attempts ?? turns, 'waited for')}
        expiresAt={allocation.expires_at}
      />
      {onServer ? (
        <p>
          The release waits for its sandboxes. Remove server first moves them to other servers, or
          delete them.
        </p>
      ) : null}
      {impact?.global_active_host && (
        <p>
          The release waits while new sandboxes start on {impact.global_active_host}. Choose another
          place for them under Servers.
        </p>
      )}
      {waits.map((words) => (
        <p key={words}>{words}</p>
      ))}
      {allocation.rotation?.last?.state === 'blocked' && (
        <p>
          The move of this server to a replacement is blocked: retry it first if you can. Once the
          release has started, the move cannot be retried. Cancel it in History after the release,
          and the replacement stays as a server of its own. The release needs an empty node: if the
          move stopped Docker here, start it again, save the files you need and remove the
          sandboxes.
        </p>
      )}
    </>
  );
}
