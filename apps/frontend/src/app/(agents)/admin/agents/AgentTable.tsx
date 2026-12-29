'use client';

import { About } from '@/components/ui/About';
import { Bone } from '@/components/ui/Bone';
import { Button } from '@/components/ui/Button';
import { DATA_ROW, DATA_TABLE, DATA_TD, DATA_TH } from '@/components/ui/dataTable';
import { ErrorText } from '@/components/ui/ErrorText';
import { Select } from '@/components/ui/Select';
import { TableScroll } from '@/components/ui/TableScroll';

import { agentName, KNOWN_AGENTS } from './agentNames';
import { AgentServers } from './AgentServers';
import DinoProgress from './DinoProgress';
import {
  isDownloading,
  isRelease,
  onlineServers,
  releaseNotes,
  savedVersionWarnings,
  versionChoices,
  type Agent,
  type VersionChange,
} from './versions';

/** Where the table is too narrow for every column, the servers go under the agent's name. */
const WIDE_COLUMN = 'hidden [@container(min-width:640px)]:table-column';
const WIDE_CELL = 'hidden [@container(min-width:640px)]:table-cell';
const NARROW = '[@container(min-width:640px)]:hidden';
/** A phone's columns keep their words and versions whole with less between them. */
const TIGHT = '[@container(max-width:639.98px)]:px-1.5';
const CELL = `${DATA_TD} ${TIGHT}`;
const ACTION =
  'whitespace-nowrap px-2.5 [@media(pointer:fine)]:min-h-7 disabled:cursor-not-allowed';

/** On a phone the newest release stands under the menu. */
const NEWEST_LINE = `${NARROW} mt-1 flex min-h-5 items-center gap-1 text-xs`;

function Columns() {
  return (
    <colgroup>
      <col />
      <col className="w-[53%] [@container(min-width:640px)]:w-[27%] [@container(min-width:900px)]:w-[29%]" />
      <col className={`${WIDE_COLUMN} w-[23%] [@container(min-width:900px)]:w-[21%]`} />
      <col className={`${WIDE_COLUMN} w-[18%] [@container(min-width:900px)]:w-[14%]`} />
      <col className="w-[4.6rem] [@container(min-width:640px)]:w-[15%] [@container(min-width:900px)]:w-[17%]" />
    </colgroup>
  );
}

function Head() {
  return (
    <thead>
      <tr>
        <th scope="col" className={`${DATA_TH} pl-0`}>
          Agent
        </th>
        <th scope="col" className={`${DATA_TH} ${TIGHT}`}>
          Version for new tasks
        </th>
        <th scope="col" className={`${DATA_TH} ${WIDE_CELL}`}>
          On servers
        </th>
        <th scope="col" className={`${DATA_TH} ${WIDE_CELL}`}>
          Newest
        </th>
        <th scope="col" className={`${DATA_TH} pr-0`}>
          <span className="sr-only">Update</span>
        </th>
      </tr>
    </thead>
  );
}

export function AgentTableOutline() {
  return (
    <TableScroll label="Agents table" container>
      <table className={`${DATA_TABLE} table-fixed`}>
        <Columns />
        <Head />
        <tbody>
          {KNOWN_AGENTS.map((runtime) => (
            <tr key={runtime} className="h-[53px] [&:last-child>*]:border-b-0">
              <td className={`${DATA_TD} pl-0`}>
                <Bone className="h-2.5 w-24" />
              </td>
              <td className={CELL}>
                <Bone className="h-8 w-full max-w-48 [@media(pointer:coarse)]:h-11" />
                <div className={NEWEST_LINE}>
                  <Bone className="h-2.5 w-24" />
                </div>
              </td>
              <td className={`${DATA_TD} ${WIDE_CELL}`}>
                <Bone className="h-2.5 w-20" />
              </td>
              <td className={`${DATA_TD} ${WIDE_CELL}`}>
                <Bone className="h-2.5 w-12" />
              </td>
              <td className={`${DATA_TD} pr-0`} />
            </tr>
          ))}
        </tbody>
      </table>
    </TableScroll>
  );
}

/**
 * How far the online servers are with an update, on average. `label` stands over the bar. With no
 * server online there is nothing to measure, and nothing downloads.
 */
function Download({ agent, wide = false }: { agent: Agent; wide?: boolean }) {
  const upgrade = agent.update?.upgrade;
  if (!upgrade) return null;
  const { version, progress } = upgrade;
  const servers = onlineServers(agent).length;
  const held = <AgentServers agent={agent} />;
  if (servers === 0) {
    return (
      <>
        {wide && held}
        <p className="break-words text-xs leading-4 text-secondary">
          {wide
            ? `${version} waits for a server`
            : `Installing ${version} waits for a server to come online.`}
        </p>
      </>
    );
  }
  const where = servers === 1 ? '1 server' : `${servers} servers`;
  return (
    <DinoProgress
      progress={progress}
      label={
        wide ? (
          held
        ) : (
          <span className="min-w-0 break-words">{`Installing ${version} on ${where}`}</span>
        )
      }
      name={`Installing ${agentName(agent.runtime)} ${version}`}
    />
  );
}

/** The newest release, quiet where new tasks already use it. */
function Newest({ agent, reading }: { agent: Agent; reading: boolean }) {
  const { update, runtime } = agent;
  if (!update) {
    return reading ? (
      <Bone className="h-2.5 w-12" />
    ) : (
      <span className="whitespace-nowrap text-muted">Not checked</span>
    );
  }
  const notes = releaseNotes(agent);
  return (
    <span className="flex min-w-0 items-center gap-1">
      <span
        className={`min-w-0 break-words tabular-nums ${update.update_available ? '' : 'text-muted'}`}
      >
        {update.latest_version ?? <span className="whitespace-nowrap">Not known</span>}
      </span>
      {notes.length > 0 && (
        <About name={`the newest ${agentName(runtime)}`}>
          {notes.map((note) => (
            <p key={note} className="break-words">
              {note}
            </p>
          ))}
        </About>
      )}
    </span>
  );
}

/** What can be done about an agent's update: start it or try it again, and go back from one. */
function offered(agent: Agent) {
  const { update } = agent;
  if (!update) return null;
  const { upgrade } = update;
  const failed = upgrade?.state === 'failed';
  const install = isRelease(agent) && !update.current_version;
  const newest = update.update_available ? update.latest_version : null;
  // A version chosen by hand that failed to download was never switched to.
  // Nor does trying a version again that was already saved leave another to go back to.
  const switched =
    upgrade?.activated_at &&
    !(failed && upgrade.kind === 'selection') &&
    upgrade.previous_version !== upgrade.version;
  return {
    verb: failed ? 'Retry' : install ? 'Install' : 'Update',
    version: failed ? upgrade.version : newest,
    /** The version before the update, null for each server's default. */
    back: switched ? { to: upgrade.previous_version } : null,
  };
}

function Actions({
  agent,
  waiting,
  onAsk,
}: {
  agent: Agent;
  waiting: boolean;
  onAsk: (change: VersionChange) => void;
}) {
  const upgrade = agent.update?.upgrade;
  if (upgrade && isDownloading(agent)) {
    // A phone says it over the bar.
    return onlineServers(agent).length === 0 ? null : (
      <p className="hidden break-words text-right text-xs text-secondary [@container(min-width:640px)]:block">
        Installing {upgrade.version}
      </p>
    );
  }
  const offer = offered(agent);
  if (!offer) return null;
  const { runtime } = agent;
  const { verb, version, back } = offer;
  const name = agentName(runtime);
  const before = back?.to ?? 'the default';
  return (
    <div className="flex flex-wrap items-center justify-end gap-1.5">
      {back && (
        <Button
          look="ghost"
          size="sm"
          aria-label={`Go back to ${before} for ${name}`}
          onClick={() => onAsk({ runtime, to: back.to ?? '', how: 'return' })}
          className={ACTION}
        >
          <span className="min-w-0 truncate">
            Go back
            {/* Beside Update there is no room for it. */}
            {!version && (
              <span className="hidden [@container(min-width:900px)]:inline"> to {before}</span>
            )}
          </span>
        </Button>
      )}
      {version && (
        <Button
          size="sm"
          aria-label={`${verb} ${name}${verb === 'Update' ? ' to' : ''} ${version}`}
          disabled={waiting}
          onClick={() => onAsk({ runtime, to: version, how: 'update' })}
          className={ACTION}
        >
          {verb}
        </Button>
      )}
    </div>
  );
}

/** Why an update failed; until it succeeds, new tasks keep the version they had. */
function failureText({ update }: Agent): string | null {
  const upgrade = update?.upgrade;
  if (upgrade?.state !== 'failed') return null;
  const kept = upgrade.activated_at
    ? ''
    : `; new tasks still use ${update?.current_version ?? 'their version'}`;
  const failure =
    upgrade.kind === 'selection'
      ? `Some servers could not download ${upgrade.version}; they start new tasks on their own default.`
      : `Updating to ${upgrade.version} failed${kept}.`;
  return upgrade.error ? `${failure} ${upgrade.error}` : failure;
}

function AgentRows({
  agent,
  asked,
  waiting,
  reading,
  onAsk,
}: {
  agent: Agent;
  /** The version chosen in the menu, while it is being confirmed. */
  asked: string | null;
  waiting: boolean;
  reading: boolean;
  onAsk: (change: VersionChange) => void;
}) {
  const { runtime, saved } = agent;
  const name = agentName(runtime);
  const failure = failureText(agent);
  const warnings = savedVersionWarnings(agent);
  const noted = failure !== null || warnings.length > 0;
  const downloading = isDownloading(agent);
  // What is said of an agent stands over its hairline.
  const cell = `${CELL} ${
    noted ? '!border-b-0' : downloading ? '[@container(max-width:639.98px)]:!border-b-0' : ''
  }`;
  return (
    <>
      <tr className={DATA_ROW}>
        <th scope="row" className={`${cell} !pl-0 font-medium`}>
          <span className="block min-w-0 break-words">{name}</span>
          <AgentServers agent={agent} className={`${NARROW} text-xs font-normal`} />
        </th>
        <td className={cell}>
          <Select
            id={`agent-version-${runtime}`}
            aria-label={`${name} version for new tasks`}
            value={asked ?? saved}
            onValueChange={(to) => {
              if (to !== saved) onAsk({ runtime, to, how: 'choose' });
            }}
            className="ui-input w-full max-w-48 tabular-nums"
            options={versionChoices(agent)}
          />
          <div className={NEWEST_LINE}>
            <span className="text-secondary">Newest:</span>
            <Newest agent={agent} reading={reading} />
          </div>
        </td>
        <td className={`${cell} ${WIDE_CELL} ${downloading ? '!py-1' : ''}`}>
          {downloading ? <Download agent={agent} wide /> : <AgentServers agent={agent} />}
        </td>
        <td className={`${cell} ${WIDE_CELL}`}>
          <Newest agent={agent} reading={reading} />
        </td>
        <td className={`${cell} !pr-0`}>
          <Actions agent={agent} waiting={waiting} onAsk={onAsk} />
        </td>
      </tr>
      {(noted || downloading) && (
        <tr className={`[&:last-child>*]:border-b-0 ${noted ? '' : NARROW}`}>
          {/* A phone has three columns, and a cell over more of them would make more. */}
          <td colSpan={3} className={`${DATA_TD} !px-0 !pt-0 text-xs leading-5`}>
            <div className="space-y-1">
              {downloading && (
                <div className={NARROW}>
                  <Download agent={agent} />
                </div>
              )}
              {failure && (
                <ErrorText role="alert" className="break-words">
                  {failure}
                </ErrorText>
              )}
              {warnings.map((line) => (
                <p key={line} className="break-words text-status-warning">
                  {line}
                </p>
              ))}
            </div>
          </td>
          <td colSpan={2} className={`${DATA_TD} ${WIDE_CELL}`} />
        </tr>
      )}
    </>
  );
}

/** Every agent, the version its new tasks get, where that is and what newer one there is. */
export function AgentTable({
  agents,
  change,
  waiting,
  reading,
  onAsk,
}: {
  agents: Agent[];
  /** The change being confirmed. */
  change: VersionChange | null;
  /** A server is not yet on the saved package registry: nothing can download from it. */
  waiting: boolean;
  /** The newest versions are not read yet. */
  reading: boolean;
  onAsk: (change: VersionChange) => void;
}) {
  return (
    <TableScroll label="Agents table" container>
      <table className={`${DATA_TABLE} table-fixed`}>
        <caption className="sr-only">Agents and their versions</caption>
        <Columns />
        <Head />
        <tbody>
          {agents.map((agent) => (
            <AgentRows
              key={agent.runtime}
              agent={agent}
              asked={
                change?.how === 'choose' && change.runtime === agent.runtime ? change.to : null
              }
              // A vendor's release does not come from the package registry.
              waiting={waiting && !isRelease(agent)}
              reading={reading}
              onAsk={onAsk}
            />
          ))}
        </tbody>
      </table>
    </TableScroll>
  );
}
