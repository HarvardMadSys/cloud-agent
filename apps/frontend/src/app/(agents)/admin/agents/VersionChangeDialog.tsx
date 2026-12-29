'use client';

import { ConfirmDialog } from '@/components/ui/ConfirmDialog';

import { agentName } from './agentNames';
import {
  downloads,
  isDownloading,
  isRelease,
  lacking,
  lackingLines,
  onlineServers,
  versionLabel,
  type Agent,
  type VersionChange,
} from './versions';

const VERBS = { choose: 'Change version', update: 'Update', return: 'Go back' };

/** New tasks use the version already: it is only downloaded again where that failed. */
const isRetry = ({ saved }: Agent, { how, to }: VersionChange) => how === 'update' && to === saved;

function title(agent: Agent, change: VersionChange): string {
  const { how, to } = change;
  const name = agentName(agent.runtime);
  if (isRetry(agent, change)) return `Download ${name} ${to} again?`;
  if (isRelease(agent) && !agent.saved) return `Install ${name} ${to}?`;
  if (how === 'update') return `Update ${name} to ${to}?`;
  const version = to || (isRelease(agent) ? 'not installed' : 'its default');
  return how === 'return'
    ? `Go back to ${name} ${to || 'default'}?`
    : `Change ${name} to ${version}?`;
}

/** The versions new tasks go from and to. */
function changeText(agent: Agent, to: string): string {
  const name = agentName(agent.runtime);
  if (isRelease(agent) && !agent.saved) return `New tasks can then run ${name}.`;
  if (isRelease(agent) && !to) return `New tasks can then no longer run ${name}.`;
  return `Now: ${versionLabel(agent, agent.saved)}. New: ${versionLabel(agent, to)}.`;
}

/** Who downloads the saved version again, and what new tasks there run until then. */
function retryLines(agent: Agent): string[] {
  const count = lacking(agent, agent.saved).length;
  const again = 'The servers that do not have it download it again.';
  return [
    `New tasks already use ${agent.saved} on every server that has it.`,
    count === 0 ? again : lackingLines(agent, agent.saved, false).join(' '),
    ...(count === 0 ? [] : [again]),
  ];
}

/**
 * Every server downloads and checks the release first, and new tasks switch once all of them have
 * it.
 */
function downloadText(agent: Agent, version: string): string {
  const count = lacking(agent, version).length || onlineServers(agent).length;
  const servers = count === 0 ? 'The servers' : `${count} servers`;
  const where = count === 1 ? '1 server downloads and checks' : `${servers} download and check`;
  return `${where} ${version} first. New tasks switch once every online server has it.`;
}

/** Asks before new tasks get another version. */
export function VersionChangeDialog({
  agent,
  change,
  waitingOn,
  busy,
  error,
  onCancel,
  onConfirm,
}: {
  agent: Agent;
  change: VersionChange;
  /** Servers not yet on the saved package registry: until they are, nothing can download. */
  waitingOn: string | null;
  busy: boolean;
  error: string | null;
  onCancel: () => void;
  onConfirm: () => void;
}) {
  const downloading = downloads(agent, change);
  const install = isRelease(agent) && !agent.saved;
  const retry = isRetry(agent, change);
  const stopped = isDownloading(agent) ? agent.update?.upgrade?.version : null;
  return (
    <ConfirmDialog
      title={title(agent, change)}
      confirmLabel={retry ? 'Download again' : install ? 'Install' : VERBS[change.how]}
      cancelLabel="Cancel"
      lang="en"
      waiting={downloading && waitingOn !== null}
      busy={busy}
      error={error}
      onCancel={onCancel}
      onConfirm={onConfirm}
    >
      {retry ? (
        retryLines(agent).map((line) => <p key={line}>{line}</p>)
      ) : (
        <p>{changeText(agent, change.to)}</p>
      )}
      {retry ? null : downloading ? (
        <p>{downloadText(agent, change.to)}</p>
      ) : (
        lackingLines(agent, change.to, true).map((line) => (
          <p key={line} className="break-words text-status-warning">
            {line}
          </p>
        ))
      )}
      {downloading && waitingOn !== null && (
        <p className="break-words text-status-warning">
          It waits until every online server uses the saved package registry. Not yet: {waitingOn}.
        </p>
      )}
      {stopped && stopped !== change.to && (
        <p className="break-words text-status-warning">This stops the installation of {stopped}.</p>
      )}
      <p>Tasks that already started keep their version.</p>
    </ConfirmDialog>
  );
}
