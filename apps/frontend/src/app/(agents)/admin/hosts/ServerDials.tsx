'use client';

import Link from 'next/link';
import { useState, type PointerEvent, type ReactNode } from 'react';

import { Bone } from '@/components/ui/Bone';
import { HIGH_FILL, RESOURCE_FILL } from '@/design/colors/charts';

import { serverHref } from '../serverName';
import { isHigh, ServerDial, type DialPart } from './ServerDial';
import { Lease, LiveState, State } from './serverCells';
import styles from './serverDials.module.css';
import { nodeKey, type MenuOf, type ServerEntry, type ServerNodeEntry } from './serverEntry';
import type { LoadCell, ServerLoad } from './serverLoad';
import type { SandboxCount } from './serverStatus';

const DIAL = 'w-[8.5rem]';

/** What the pointer is on: a ring or its figure, and a machine of a group. */
interface Pointed {
  part: DialPart | null;
  node: string | null;
  /** The `title` of what is there, which the links lying over it keep from showing. */
  title: string | null;
}
const NOWHERE: Pointed = { part: null, node: null, title: null };

/** The links lie over what the card shows, so this looks under them. */
function pointedAt(event: PointerEvent): Pointed {
  if (event.pointerType === 'touch') return NOWHERE;
  const card = event.currentTarget;
  const under = document
    .elementsFromPoint(event.clientX, event.clientY)
    .filter((element) => element !== card && card.contains(element));
  const named = (attribute: string) =>
    under.find((element) => element.hasAttribute(attribute))?.getAttribute(attribute) ?? null;
  return {
    part: named('data-part') as DialPart | null,
    node: named('data-node'),
    title: named('title'),
  };
}

/** One figure of the card, with the colour of its ring. */
function Figure({
  part,
  label,
  high = false,
  quiet = false,
  missing = false,
  title,
  children,
}: {
  part: DialPart;
  label: string;
  high?: boolean;
  /** Read too long ago. */
  quiet?: boolean;
  /** There is no figure, only why. */
  missing?: boolean;
  title: string | null | undefined;
  children: ReactNode;
}) {
  const ink = quiet || missing ? 'text-muted' : high ? 'text-status-warning' : 'text-foreground';
  const swatch = quiet || missing ? 'bg-border-strong' : high ? HIGH_FILL : RESOURCE_FILL[part];
  return (
    <div
      data-part={part}
      title={title ?? undefined}
      className="flex flex-wrap items-baseline justify-between gap-x-2 py-2"
    >
      <dt className="flex items-center gap-2 text-secondary">
        <span aria-hidden="true" className={`h-2 w-2 shrink-0 rounded-full ${swatch}`} />
        {label}
      </dt>
      <dd
        className={`ml-auto whitespace-nowrap text-right ${missing ? 'text-xs leading-5' : 'font-medium tabular-nums'} ${ink}`}
      >
        {children}
      </dd>
    </div>
  );
}

function LoadFigure({
  part,
  label,
  cell,
  stale,
}: {
  part: 'cpu' | 'memory';
  label: string;
  cell: LoadCell | undefined;
  stale: boolean;
}) {
  const measured = cell !== undefined && cell.share !== null;
  return (
    <Figure
      part={part}
      label={label}
      quiet={stale}
      missing={!measured}
      high={measured && isHigh(cell)}
      title={cell?.title}
    >
      {cell?.text ?? 'Not measured'}
    </Figure>
  );
}

function turnsText(load: ServerLoad | null): string {
  if (!load) return 'None';
  const { running, limit, text } = load.slots;
  return limit === null ? text : `${running} of ${limit}`;
}

/** The dial with its figures: the server's, or those of the machine pointed at in its group. */
function Reading({
  server,
  node,
  part,
}: {
  server: ServerEntry;
  node: ServerNodeEntry | undefined;
  part: DialPart | null;
}) {
  const { load, open } = node ?? server;
  const stale = load?.stale ?? false;
  const several = server.nodes !== undefined && node === undefined && load !== null;
  return (
    <div className="flex items-center gap-5">
      <ServerDial load={load} closed={!open} making={server.making} shown={part} className={DIAL} />
      <div className="min-w-0 flex-1">
        <dl className="divide-y divide-border/60 text-[13px] leading-5">
          <Figure
            part="turns"
            label="Turns"
            quiet={stale}
            missing={!load}
            title={load?.slots.title}
          >
            {turnsText(load)}
          </Figure>
          <LoadFigure
            part="cpu"
            label={several ? 'Top CPU' : 'CPU'}
            cell={load?.cpu}
            stale={stale}
          />
          <LoadFigure
            part="memory"
            label={several ? 'Top memory' : 'Memory'}
            cell={load?.memory}
            stale={stale}
          />
        </dl>
      </div>
    </div>
  );
}

const NODE_COLUMNS =
  'grid grid-cols-[2.25rem_minmax(0,1fr)_3.5rem_2.5rem_3.25rem] items-center gap-x-2';

/** A machine's CPU or memory. A screen reader hears the label here, not over the column. */
function NodeLoad({
  part,
  label,
  cell,
  stale,
}: {
  part: 'cpu' | 'memory';
  label: string;
  cell?: LoadCell;
  stale: boolean;
}) {
  const measured = cell !== undefined && cell.share !== null;
  const ink = stale || !measured ? 'text-muted' : isHigh(cell) ? 'text-status-warning' : '';
  return (
    <span
      data-part={part}
      title={cell?.title ?? undefined}
      className={`text-right tabular-nums ${ink}`}
    >
      <span className="sr-only">{label} </span>
      {measured ? (
        cell.text
      ) : (
        <>
          <span aria-hidden="true">–</span>
          <span className="sr-only">not measured</span>
        </>
      )}
    </span>
  );
}

function NodeLine({ node, server }: { node: ServerNodeEntry; server: ServerEntry }) {
  const { load } = node;
  const stale = load?.stale ?? false;
  const unmeasured = load && load.cpu.share === null ? load.cpu : null;
  return (
    <li
      aria-label={node.name}
      data-node={node.id}
      data-row={nodeKey(server, node)}
      className={`${NODE_COLUMNS} relative z-[2] border-t border-border/60 py-2`}
    >
      <ServerDial small load={load} closed={!node.open} className="row-span-2 w-9" />
      <Link
        data-row-opener=""
        href={serverHref(node.host ?? server.id)}
        className="min-w-0 font-medium text-foreground underline-offset-2 after:absolute after:inset-0 after:rounded-sm hover:text-accent hover:underline focus-visible:outline-none focus-visible:after:ring-2 focus-visible:after:ring-focus"
      >
        <span title={node.name} className="block truncate">
          {node.name}
        </span>
      </Link>
      <span
        data-part="turns"
        title={load?.slots.title ?? undefined}
        className={`text-right tabular-nums ${stale || !load ? 'text-muted' : ''}`}
      >
        <span className="sr-only">Turns </span>
        {turnsText(load)}
      </span>
      <NodeLoad part="cpu" label="CPU" cell={load?.cpu} stale={stale} />
      <NodeLoad part="memory" label="Memory" cell={load?.memory} stale={stale} />
      <div className="col-span-4 col-start-2 flex flex-wrap gap-x-3 text-xs leading-4 text-secondary">
        <State label={node.status} />
        <span>{sandboxesText(node.sandboxes)}</span>
        {unmeasured && unmeasured.text !== 'Not measured' && (
          <span title={unmeasured.title ?? undefined}>{unmeasured.text}</span>
        )}
      </div>
    </li>
  );
}

/** Every machine of a group, each with its own dial, in as many columns as there is room for. */
function Nodes({ nodes, server }: { nodes: ServerNodeEntry[]; server: ServerEntry }) {
  return (
    <div className="min-w-0 text-[13px] leading-5">
      <div className={`${styles.nodes} pb-2 text-xs text-secondary`}>
        {nodes.slice(0, 3).map((node, column) => (
          <div key={node.id} className={`${NODE_COLUMNS} ${styles.headings}`}>
            <span className="col-span-2">
              {column === 0 && `${nodes.filter(({ apart }) => !apart).length} nodes`}
            </span>
            {['Turns', 'CPU', 'Memory'].map((heading) => (
              <span key={heading} aria-hidden="true" className="text-right">
                {heading}
              </span>
            ))}
          </div>
        ))}
      </div>
      <ul aria-label={`Nodes of ${server.name}`} className={styles.nodes}>
        {nodes.map((node) => (
          <NodeLine key={node.id} node={node} server={server} />
        ))}
      </ul>
    </div>
  );
}

function ServerCard({ server, menuOf }: { server: ServerEntry; menuOf?: MenuOf }) {
  const [{ part, node: pointed, title }, setPointed] = useState<Pointed>(NOWHERE);
  const point = (next: Pointed) =>
    setPointed((now) =>
      now.part === next.part && now.node === next.node && now.title === next.title ? now : next,
    );
  const { nodes } = server;
  const node = nodes?.find(({ id }) => id === pointed);
  const { load } = node ?? server;
  // A ring has no `title` of its own.
  const ring = part && (part === 'turns' ? load?.slots.title : load?.[part].title);
  return (
    <li
      aria-label={server.name}
      data-row={server.id}
      title={title ?? ring ?? undefined}
      onPointerMove={(event) => point(pointedAt(event))}
      onPointerLeave={() => point(NOWHERE)}
      className={`ui-card relative isolate flex min-w-0 flex-col p-5 transition-[border-color,box-shadow] hover:border-border-strong hover:shadow-md ${nodes ? styles.group : ''}`}
    >
      <div className="flex items-baseline gap-3">
        <Link
          data-row-opener=""
          href={serverHref(server.id)}
          className="min-w-0 break-words text-[15px] font-semibold leading-5 text-foreground after:absolute after:inset-0 after:z-[1] after:rounded-xl focus-visible:outline-none focus-visible:after:ring-2 focus-visible:after:ring-focus"
        >
          {server.name}
        </Link>
        <span className="ml-auto shrink-0 text-xs text-secondary">{server.source}</span>
        {/* Over the link that covers the card, in the middle of the name's first line. */}
        {menuOf && (
          <span className="relative z-[2] flex h-5 shrink-0 items-center self-start">
            {menuOf(server.id)}
          </span>
        )}
      </div>
      <div className="mt-1 flex flex-wrap items-baseline justify-between gap-x-3 text-[13px] leading-5">
        <LiveState read={server.status} />
        {server.selected && (
          <span className="text-xs font-medium text-accent">New sandboxes start here</span>
        )}
      </div>
      <div className={`mt-4 ${nodes ? styles.parts : ''}`}>
        <Reading server={server} node={node} part={part} />
        {nodes && <Nodes nodes={nodes} server={server} />}
      </div>
      {server.warning && (
        <p className="mt-4 text-pretty text-xs text-status-warning">
          {server.warning}
          {server.warningHref && (
            <>
              {' '}
              {/* Over the link that covers the card. */}
              <Link
                href={server.warningHref}
                className="ui-focus-ring relative z-[2] rounded-sm underline underline-offset-2"
              >
                Open the account
              </Link>
            </>
          )}
        </p>
      )}
      <div className="mt-auto pt-4">
        <div className="flex items-baseline justify-between gap-3 border-t border-border/60 pt-3 text-[13px] leading-5 tabular-nums text-secondary">
          <span>{sandboxesText(server.sandboxes)}</span>
          <Lease lease={server.lease && { ...server.lease, nodes: 1 }} none="No lease" />
        </div>
      </div>
    </li>
  );
}

function sandboxesText(count: SandboxCount | null): string {
  if (count === null) return 'Sandboxes not read';
  const { running, stopped } = count;
  if (running + stopped === 0) return 'No sandboxes';
  const some = (running || stopped) === 1 ? 'sandbox' : 'sandboxes';
  if (running === 0) return `${stopped} ${some} stopped`;
  return `${running} ${some} running${stopped > 0 ? ` · ${stopped} stopped` : ''}`;
}

/** The servers as cards, each with its dial. */
export function ServerDials({ servers, menuOf }: { servers: ServerEntry[]; menuOf?: MenuOf }) {
  return (
    <div className={styles.list}>
      <ul aria-label="Server inventory" className={styles.grid}>
        {[...servers.filter(({ nodes }) => nodes), ...servers.filter(({ nodes }) => !nodes)].map(
          (server) => (
            <ServerCard key={server.id} server={server} menuOf={menuOf} />
          ),
        )}
      </ul>
    </div>
  );
}

/** Three cards, while the servers are read. */
export function ServerDialsOutline() {
  return (
    <div className={styles.list}>
      <div className={styles.grid}>
        {[0, 1, 2].map((card) => (
          <div key={card} className="ui-card p-5">
            <Bone className="my-1 h-3 w-32" />
            <Bone className="mb-1 mt-3 h-3 w-16" />
            <div className="mt-4 flex items-center gap-5">
              <Bone className={`aspect-square !rounded-full ${DIAL}`} />
              <div className="flex flex-1 flex-col gap-6">
                <Bone className="h-3" />
                <Bone className="h-3" />
                <Bone className="h-3" />
              </div>
            </div>
            <div className="mt-4 border-t border-border/60 pt-3">
              <Bone className="my-1 h-3 w-24" />
            </div>
          </div>
        ))}
      </div>
    </div>
  );
}
