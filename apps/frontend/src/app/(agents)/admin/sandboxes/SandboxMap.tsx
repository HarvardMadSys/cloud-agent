'use client';

import { useRouter } from 'next/navigation';
import { useCallback, useEffect, useMemo, useRef, useState, type MouseEvent } from 'react';
import { flushSync } from 'react-dom';

import { Bone } from '@/components/ui/Bone';
import { FilterChip } from '@/components/ui/FilterChip';
import { Section } from '@/components/ui/Section';
import { ShowMore } from '@/components/ui/ShowMore';
import { useTouchScreen } from '@/lib/touchScreen';

import { useShownNames } from '../accountNames';
import { adminSandboxHref } from '../adminLinks';
import { countOf, formatAge } from '../shared';
import { serverNow } from './liveReadings';
import type { SandboxObservation } from './present';
import { sandboxName } from './sandboxColumns';
import {
  ACTIVITIES,
  byIdle,
  cellsShown,
  kindOf,
  mapServers,
  type MapServer,
  type SandboxActivityFilter,
} from './sandboxKinds';
import styles from './sandboxMap.module.css';

const CELL_PX = 24;
/** Folded, the blocks take two rows, and a map with one row has as much room for its cells. */
const ROWS = 2;
const LINES = 3;
const SMALL = 'text-xs leading-4';

export interface SandboxMapProps {
  /** Null until they are read. */
  running: SandboxObservation[] | null;
  /** The hosts that have stopped answering, and how long ago. */
  silent: ReadonlyMap<string, string>;
  /** The sandboxes that the filters leave, or null while they leave them all. */
  kept: ReadonlySet<string> | null;
  /** Those that every filter but Activity leaves, which the key counts. */
  counted: SandboxObservation[];
  /** What each host is called. */
  hosts: { value: string; label: string }[];
  host: string;
  activity: SandboxActivityFilter;
  onFilter: (next: { host?: string; activity?: SandboxActivityFilter }) => void;
  /** Once a phone, where the list is out of sight, has chosen a server. */
  onChosen: () => void;
  ticked: ReadonlySet<string>;
  onTick: (ids: string[], on: boolean) => void;
}

/** How many cells fit on a line of a block, and how many blocks beside each other. */
function useRoom() {
  const [room, setRoom] = useState({ perLine: 0, columns: 1 });
  const watch = useCallback((blocks: HTMLDivElement | null) => {
    if (!blocks) return;
    const measure = () => {
      const widths = getComputedStyle(blocks).gridTemplateColumns.split(' ');
      // The outer two pixels of the first and last cell stand outside of the block.
      const perLine = Math.floor(((parseFloat(widths[0]) || 336) + 4) / CELL_PX);
      const columns = widths.length;
      setRoom((last) =>
        last.perLine === perLine && last.columns === columns ? last : { perLine, columns },
      );
    };
    measure();
    if (typeof ResizeObserver === 'undefined') return;
    const observer = new ResizeObserver(measure);
    observer.observe(blocks);
    return () => observer.disconnect();
  }, []);
  return { ...room, watch };
}

/** The hosts in the order they had when they were first read, so that a refresh moves none. */
function useStill(servers: Map<string, MapServer>): MapServer[] {
  const [order, setOrder] = useState<string[]>([]);
  const added = byIdle(servers).filter((host) => !order.includes(host));
  if (added.length > 0) setOrder([...order, ...added]);
  return [...order, ...added].flatMap((host) => servers.get(host) ?? []);
}

/** `values` and all that they have been: a button that was there stays, with the focus on it. */
function useSeen<T>(values: T[]): ReadonlySet<T> {
  const [seen, setSeen] = useState<ReadonlySet<T>>(() => new Set(values));
  if (values.every((value) => seen.has(value))) return seen;
  const next = new Set([...seen, ...values]);
  setSeen(next);
  return next;
}

/** The row of the list under the pointer, whose cell is ringed. */
function usePointedRow(): string | null {
  const [row, setRow] = useState<string | null>(null);
  useEffect(() => {
    const point = ({ target, pointerType }: PointerEvent) => {
      if (pointerType !== 'mouse' || !(target instanceof Element)) return;
      setRow(target.closest<HTMLElement>('tr[data-row]')?.dataset.row ?? null);
    };
    document.addEventListener('pointerover', point);
    return () => document.removeEventListener('pointerover', point);
  }, []);
  return row;
}

/** `Idle 3h`, `Running a turn`: what a sandbox does, as short as it can be said. */
function doing(row: SandboxObservation, silent: string | undefined): string {
  const kind = kindOf(row.sandbox, silent !== undefined);
  if (silent !== undefined) return silent;
  if (kind !== 'idle') return ACTIVITIES.find(({ value }) => value === kind)!.label;
  const idle =
    (serverNow(row, performance.now()) - Date.parse(row.sandbox.last_activity_at)) / 1000;
  const stays = row.sandbox.idle_deadline ? '' : ' · Does not stop by itself';
  return `Idle ${Number.isFinite(idle) ? formatAge(idle).replace(' ago', '') : ''}`.trim() + stays;
}

/** `Port the tokenizer · Ada Marsh · Idle 3h`. */
function saidOf(
  row: SandboxObservation,
  owner: string | undefined,
  silent: ReadonlyMap<string, string>,
): string {
  const { host, last_incident } = row.sandbox;
  const incident = last_incident && `Incident: ${last_incident.replace(/[._]+/g, ' ')}`;
  const parts = [sandboxName(row), owner, doing(row, silent.get(host)), incident];
  return parts.filter(Boolean).join(' · ');
}

/** What the running sandboxes do, by the server they are on. It filters the list under it. */
export function SandboxMap({ running, ...props }: SandboxMapProps) {
  if (running === null) return <Outline />;
  if (running.length > 0) return <MapOf running={running} {...props} />;
  return (
    <Section title="By server" className="mt-3">
      <p className={`${styles.map} pt-2 text-[13px] leading-5 text-secondary`}>
        No server has a sandbox running.
      </p>
    </Section>
  );
}

function MapOf({
  running,
  silent,
  kept,
  counted,
  hosts,
  host: chosen,
  activity,
  onFilter,
  onChosen,
  ticked,
  onTick,
}: SandboxMapProps & { running: SandboxObservation[] }) {
  const router = useRouter();
  const { perLine, columns, watch } = useRoom();
  const narrow = columns === 1;
  const servers = useStill(useMemo(() => mapServers(running, silent), [running, silent]));
  const [all, setAll] = useState(false);
  const [pointed, setPointed] = useState<string | null>(null);
  const row = usePointedRow();
  const names = useMemo(() => new Map(hosts.map(({ value, label }) => [value, label])), [hosts]);
  // A cell is too small for a finger, which presses the whole block instead.
  const finger = useTouchScreen() || narrow;
  const opened = useSeen([chosen]);
  const shown = servers.filter(({ host }, at) => all || at < columns * ROWS || opened.has(host));
  const lines = all || servers.length <= columns ? LINES : 1;

  const map = useRef<HTMLDivElement>(null);
  /** The button goes with its press, so the first server that it added takes the focus. */
  function showAll() {
    const before = new Set(shown.map(({ host }) => host));
    flushSync(() => setAll(true));
    const named = map.current?.querySelectorAll<HTMLElement>('button[data-server]') ?? [];
    [...named].find(({ dataset }) => !before.has(dataset.server!))?.focus();
  }

  /** The cells are links for a mouse, and all have one handler. */
  function press(event: MouseEvent<HTMLElement>) {
    const cell = (event.target as Element).closest<HTMLAnchorElement>('a[data-id]');
    if (!cell || event.metaKey || event.ctrlKey || event.shiftKey) return;
    event.preventDefault();
    const id = cell.dataset.id!;
    // One that is not in the list under the map cannot be ticked there.
    if (ticked.size > 0 && 'off' in cell.dataset) return;
    if (ticked.size > 0) onTick([id], !ticked.has(id));
    else router.push(adminSandboxHref(id));
  }

  const block = (server: MapServer) => {
    const { host, sandboxes } = server;
    const isChosen = host === chosen;
    const folded = cellsShown(sandboxes.length, perLine, lines);
    return (
      <Block
        key={host}
        server={server}
        name={names.get(host) ?? host}
        silent={silent.get(host)}
        chosen={isChosen}
        finger={finger}
        room={isChosen ? sandboxes.length : folded}
        kept={kept}
        ticked={ticked}
        row={row}
        onChoose={() => {
          // The block takes its full height before the list under it is looked for.
          flushSync(() => onFilter({ host: isChosen ? '' : host }));
          if (narrow && !isChosen) onChosen();
        }}
      />
    );
  };

  return (
    <Section
      title="By server"
      className="relative mt-3"
      actions={
        shown.length < servers.length && (
          // Under a finger it is taller than the heading's row, which keeps its height.
          <ShowMore onClick={showAll} className="[@media(pointer:coarse)]:-my-1.5">
            Show all {servers.length} <span className="sr-only">servers</span>
          </ShowMore>
        )
      }
    >
      <ReadingLine
        row={running.find(({ sandbox }) => sandbox.id === pointed) ?? null}
        silent={silent}
        besideButton={shown.length < servers.length}
        rest={kept ? `${kept.size} of ${countOf(running.length, 'sandbox', 'sandboxes')}` : ''}
      />
      <div ref={map} className={`${styles.map} pt-2`}>
        <div
          ref={watch}
          className={styles.blocks}
          data-ticking={ticked.size > 0 || undefined}
          onClick={press}
          onPointerOver={(event) =>
            setPointed(
              (event.target as Element).closest<HTMLElement>('a[data-id]')?.dataset.id ?? null,
            )
          }
          onPointerLeave={() => setPointed(null)}
        >
          {perLine > 0 && shown.map(block)}
        </div>
        <Key
          running={running}
          counted={counted}
          silent={silent}
          activity={activity}
          onFilter={onFilter}
        />
      </div>
    </Section>
  );
}

/** Reads out the cell under the mouse, in a place of its own beside the heading. */
function ReadingLine({
  row,
  silent,
  besideButton,
  rest,
}: {
  row: SandboxObservation | null;
  silent: ReadonlyMap<string, string>;
  besideButton: boolean;
  /** What stands there while nothing is pointed at. */
  rest: string;
}) {
  const owner = useShownNames([row?.sandbox.user_id]);
  const words = row ? saidOf(row, owner(row.sandbox.user_id)[0], silent) : rest;
  return (
    <p
      aria-hidden
      className={`absolute left-28 top-0 truncate ${besideButton ? 'right-24' : 'right-0'} text-right !leading-8 tabular-nums ${SMALL} ${row ? 'text-foreground' : 'text-secondary'}`}
    >
      {words}
    </p>
  );
}

/** On the line of the cells, in the room of two. */
const MORE =
  'flex h-6 w-12 items-center justify-center text-xs font-medium tabular-nums text-secondary';

const WORDS = { executing: 'running', busy: 'in use', idle: 'idle' } as const;

function Block({
  server: { host, sandboxes, counts },
  name,
  silent,
  chosen,
  finger,
  room,
  kept,
  ticked,
  row,
  onChoose,
}: {
  server: MapServer;
  name: string;
  silent: string | undefined;
  chosen: boolean;
  /** The whole block is the button, and its cells are only seen. */
  finger: boolean;
  /** How many of its cells are drawn. */
  room: number;
  kept: ReadonlySet<string> | null;
  ticked: ReadonlySet<string>;
  row: string | null;
  onChoose: () => void;
}) {
  const summary = (['executing', 'busy', 'idle'] as const)
    .filter((kind) => counts[kind] > 0)
    .map((kind) => `${counts[kind]} ${WORDS[kind]}`)
    .join(', ');
  const more = sandboxes.length - room;
  const named = useRef<HTMLButtonElement>(null);
  return (
    <div className="relative min-w-0">
      <div className="mb-1.5 flex items-baseline gap-3 text-[13px] leading-5">
        <button
          type="button"
          ref={named}
          data-server={host}
          aria-pressed={chosen}
          title={name === host ? name : `${name}\n${host}`}
          onClick={onChoose}
          className={`ui-focus-ring min-w-0 truncate rounded text-left font-medium hover:text-accent ${chosen ? 'text-accent' : 'text-foreground'} ${finger ? 'after:absolute after:-inset-x-1 after:-inset-y-1.5 after:z-[1]' : ''}`}
        >
          {name}
          {chosen ? <span aria-hidden> ×</span> : null}
        </button>
        <span
          className={`ml-auto shrink-0 tabular-nums ${SMALL} ${silent ? 'font-medium text-status-warning' : 'text-secondary'}`}
        >
          {silent ?? summary}
        </span>
      </div>
      {/* The list has every one of them as a row, for the keyboard and a screen reader. */}
      <div className={styles.cells}>
        <div aria-hidden className="contents">
          {sandboxes.slice(0, room).map(({ sandbox }) => (
            <a
              key={sandbox.id}
              href={adminSandboxHref(sandbox.id)}
              tabIndex={-1}
              draggable={false}
              data-id={sandbox.id}
              data-off={(kept && !kept.has(sandbox.id)) || undefined}
              data-ringed={ticked.has(sandbox.id) || row === sandbox.id || undefined}
              className={styles.cell}
            >
              <span className={styles.mark} data-kind={kindOf(sandbox, silent !== undefined)}>
                {sandbox.last_incident ? <span className={styles.incident} /> : null}
              </span>
            </a>
          ))}
        </div>
        {more > 0 ? (
          finger ? (
            <span className={MORE}>
              +{more} <span className="sr-only">more</span>
            </span>
          ) : (
            <ShowMore
              onClick={() => {
                // The button goes with its press.
                named.current?.focus();
                onChoose();
              }}
              className={`!min-h-0 ${MORE}`}
            >
              +{more} <span className="sr-only">more on {name}</span>
            </ShowMore>
          )
        ) : null}
      </div>
    </div>
  );
}

/** What each colour means, and how many sandboxes it leaves in the list as a filter. */
function Key({
  running,
  counted,
  silent,
  activity,
  onFilter,
}: {
  running: SandboxObservation[];
  counted: SandboxObservation[];
  silent: ReadonlyMap<string, string>;
  activity: SandboxActivityFilter;
  onFilter: SandboxMapProps['onFilter'];
}) {
  const countKinds = (rows: SandboxObservation[]) => {
    const counts = new Map<SandboxActivityFilter, number>();
    const add = (kind: SandboxActivityFilter) => counts.set(kind, (counts.get(kind) ?? 0) + 1);
    for (const { sandbox } of rows) {
      add(kindOf(sandbox, silent.has(sandbox.host)));
      if (sandbox.last_incident) add('incident');
    }
    return counts;
  };
  const counts = countKinds(counted);
  const shown = useSeen(['executing', 'idle', activity, ...countKinds(running).keys()]);
  return (
    // On one line, which scrolls where it is too long, so that the map keeps its height.
    <div
      role="group"
      aria-label="Activity"
      className="-mx-3 -mb-1 mt-2 flex gap-0.5 overflow-x-auto px-1 py-1 [scrollbar-width:none]"
    >
      {ACTIVITIES.filter(({ value }) => value !== 'all' && shown.has(value)).map(
        ({ value, label }) => (
          <FilterChip
            key={value}
            pressed={value === activity}
            count={counts.get(value) ?? 0}
            onClick={() => onFilter({ activity: value === activity ? 'all' : value })}
            className={`shrink-0 ${value === 'incident' ? styles.apart : ''}`}
          >
            <span aria-hidden data-kind={value} className={`mr-1 ${styles.swatch}`} />
            {label}
          </FilterChip>
        ),
      )}
    </div>
  );
}

/** Two rows of servers with a line of cells each. */
function Outline() {
  return (
    <Section title="By server" className="mt-3">
      <div className={`${styles.map} pt-2`}>
        <div className={`${styles.blocks} ${styles.outlined}`}>
          {['w-3/4', 'w-1/2', 'w-3/5', 'w-2/5'].map((width) => (
            <div key={width}>
              <Bone className="mb-[calc(0.375rem+5px)] mt-[5px] h-2.5 w-24" />
              <Bone className={`h-5 ${width}`} />
            </div>
          ))}
        </div>
        <div className="mt-3 flex min-h-7 items-center [@media(pointer:coarse)]:min-h-11">
          <Bone className="h-2.5 w-40" />
        </div>
      </div>
    </Section>
  );
}
