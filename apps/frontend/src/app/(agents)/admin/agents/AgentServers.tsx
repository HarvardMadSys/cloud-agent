'use client';

import { useState } from 'react';

import { DATA_ROW, DATA_TABLE, DATA_TD, DATA_TH } from '@/components/ui/dataTable';
import { DialogFrame } from '@/components/ui/DialogFrame';
import { EmptyState } from '@/components/ui/EmptyState';
import { ForwardIcon } from '@/components/ui/icons';
import { TableScroll } from '@/components/ui/TableScroll';

import { hostStatusLabel } from '../hosts/format';
import { agentName } from './agentNames';
import { isRelease, reach, releaseNotes, versionLabel, type Agent } from './versions';

/** What each server holds of one agent. */
function AgentServersDialog({ agent, onClose }: { agent: Agent; onClose: () => void }) {
  const { runtime, servers, saved, update } = agent;
  const name = agentName(runtime);
  return (
    <DialogFrame
      size="xl"
      title={`${name} on servers`}
      closeLabel="Close"
      onClose={onClose}
      lang="en"
    >
      <div className="space-y-4">
        <div className="space-y-1 text-sm leading-6 text-secondary">
          <p>
            New tasks use: <span className="text-foreground">{versionLabel(agent, saved)}</span>.
            {update?.latest_version ? ` Newest: ${update.latest_version}.` : ''}
          </p>
          {releaseNotes(agent).map((note) => (
            <p key={note} className="break-words">
              {note}
            </p>
          ))}
        </div>
        {servers.length === 0 ? (
          <EmptyState>No active servers have reported versions yet.</EmptyState>
        ) : (
          <TableScroll label={`${name} versions table`}>
            <table className={DATA_TABLE}>
              <caption className="sr-only">{name} versions on each server</caption>
              <thead>
                <tr>
                  <th scope="col" className={`${DATA_TH} pl-0`}>
                    Server
                  </th>
                  <th scope="col" className={DATA_TH}>
                    Default
                  </th>
                  <th scope="col" className={`${DATA_TH} pr-0`}>
                    Available versions
                  </th>
                </tr>
              </thead>
              <tbody>
                {servers.map(({ name: server, host }) => (
                  <tr key={host.host} className={DATA_ROW}>
                    <th scope="row" className={`${DATA_TD} pl-0 font-medium`}>
                      {server}
                      {host.status !== 'online' && (
                        <span className="block text-xs font-normal capitalize text-muted">
                          {hostStatusLabel(host)}
                        </span>
                      )}
                    </th>
                    <td className={`${DATA_TD} tabular-nums`}>
                      {host.runtime_versions?.[runtime] ??
                        (isRelease(agent) ? 'None' : 'Not reported')}
                    </td>
                    <td className={`${DATA_TD} pr-0 tabular-nums`}>
                      {host.runtime_versions_available?.[runtime]?.join(', ') || 'Not reported'}
                    </td>
                  </tr>
                ))}
              </tbody>
            </table>
          </TableScroll>
        )}
      </div>
    </DialogFrame>
  );
}

/** On how many servers an agent's version is; it opens the versions each one holds. */
export function AgentServers({ agent, className = '' }: { agent: Agent; className?: string }) {
  const [open, setOpen] = useState(false);
  const { text, whole } = reach(agent);
  return (
    <>
      <button
        type="button"
        aria-label={`${agentName(agent.runtime)} on servers: ${text}`}
        aria-haspopup="dialog"
        onClick={() => setOpen(true)}
        // A finger gets 44px over a line that stays as tall as its words.
        className={`ui-focus-ring group/servers relative inline-flex items-center gap-1 rounded-sm text-left hover:underline [@media(pointer:coarse)]:after:absolute [@media(pointer:coarse)]:after:inset-x-0 [@media(pointer:coarse)]:after:top-1/2 [@media(pointer:coarse)]:after:h-11 [@media(pointer:coarse)]:after:-translate-y-1/2 [@media(pointer:coarse)]:after:content-[''] ${
          whole ? '' : 'text-status-warning'
        } ${className}`}
      >
        {text}
        <ForwardIcon size={12} className="text-muted" />
      </button>
      {open && <AgentServersDialog agent={agent} onClose={() => setOpen(false)} />}
    </>
  );
}
