import Link from 'next/link';
import { useEffect, useId, useState, type HTMLAttributes } from 'react';
import { useT } from '@/components/providers';
import { isActiveConversationState } from '../conversationJob';
import { ArchiveIcon } from './ArchiveControls';
import { projectLabel, projectTitle } from './conversations';
import { REVIEW_MARK, useRowStatus } from './ConversationStatusIcon';
import { FamilyStatusIcon, hiddenUnread } from './FamilyStatusIcon';
import { ForkChevron, forkIndent, parentLayout } from './ForkChevron';
import { activityLabel } from './relativeTime';
import type { ConversationReader } from './sidebarReadQueue';
import type { TreeRow } from './sidebarTree';
import { useForkTree, type ForkOptions } from './useForkTree';
import { byRecentActivity } from './sidebarSort';
import { useConversationList, type SidebarConversation } from './useConversationList';
import { useSessionReview } from './useSessionReview';
import { SessionReviewBadge } from './SessionReviewBadge';
import { SIDEBAR_ROW_ICON_BUTTON } from './sidebarIconButton';
import { PinIcon, TaskRowMenu } from './TaskRowMenu';
import { useRowLongPress } from './useRowLongPress';
import { useRowOpening } from './useRowOpening';
import { ActiveRowBar } from './ActiveRowBar';
import { taskFlipKey, taskFlipUnder } from './useSidebarRowMotion';
import { EagerLink } from '@/components/ui/EagerLink';
import { ErrorText } from '@/components/ui/ErrorText';
export function Highlight({ text, query }: { text: string; query: string }) {
  if (!query) return <>{text}</>;
  const pieces = [];
  let offset = 0;
  // Match against the original string: Unicode case conversion can change its length.
  const escaped = query.replace(/[.*+?^${}()|[\]\\]/g, '\\$&');
  const pattern = new RegExp(escaped, 'giu');
  for (const match of text.matchAll(pattern)) {
    const index = match.index;
    pieces.push(
      text.slice(offset, index),
      <mark key={index} className="rounded bg-accent/10 text-accent">
        {match[0]}
      </mark>,
    );
    offset = index + match[0].length;
  }
  pieces.push(text.slice(offset));
  return <>{pieces}</>;
}
export type SidebarReorderProps = HTMLAttributes<HTMLDivElement> & {
  'data-drop-position'?: 'before' | 'after';
};
function DropIndicator({ position }: { position?: 'before' | 'after' }) {
  return position ? (
    <span
      aria-hidden="true"
      className={`pointer-events-none absolute inset-x-0 z-10 h-px bg-accent ${position === 'after' ? 'bottom-0' : 'top-0'}`}
    />
  ) : null;
}
/**
 * With a mouse, a row's Pin, Archive and More show on hover or focus over the row's time, without
 * narrowing the title. Pin and Archive are for the pointer only: the keyboard reaches both through
 * More. In the narrow drawer and on a touch screen More always shows, and a long press opens its
 * menu. A disabled button is dimmed only where it shows: a bare `disabled:opacity-60` outranks
 * `opacity-0`. The buttons fade in and leave at once, or they would be drawn over the time that
 * comes back.
 */
const SHOWN_ON_HOVER =
  'opacity-0 group-[:not(:hover):not(:focus-within)]:transition-none focus:opacity-100 group-hover:opacity-100 group-focus-within:opacity-100 disabled:cursor-wait group-hover:disabled:opacity-60 group-focus-within:disabled:opacity-60';
/**
 * 32 px to hit, 28 px painted. Pin and Archive give up the 4 px of edge they share with the next
 * button, so the painted squares touch.
 */
const ROW_QUICK_ACTION = `${SIDEBAR_ROW_ICON_BUTTON} ${SHOWN_ON_HOVER} -mr-1 max-md:hidden [@media(pointer:coarse)]:hidden`;
const ROW_MORE = `${SIDEBAR_ROW_ICON_BUTTON} ${SHOWN_ON_HOVER} max-md:h-11 max-md:w-11 max-md:opacity-100 max-md:disabled:opacity-60 [@media(pointer:coarse)]:opacity-100 [@media(pointer:coarse)]:disabled:opacity-60`;
/**
 * Not moved with a transform: More's menu is drawn inside at a fixed position, which a transformed
 * ancestor would re-anchor.
 */
const ROW_ACTIONS = 'absolute inset-y-0 right-0 flex items-center';
/** Where the actions show only on hover or focus, the row's content fades out under them. */
const GIVES_WAY_TO_ACTIONS =
  'md:[@media(pointer:fine)]:group-hover:invisible md:[@media(pointer:fine)]:group-focus-within:invisible';
const FADE_UNDER_ACTIONS =
  'md:[@media(pointer:fine)]:group-hover:[mask-image:linear-gradient(to_left,transparent_5rem,#000_6rem)] md:[@media(pointer:fine)]:group-focus-within:[mask-image:linear-gradient(to_left,transparent_5rem,#000_6rem)]';

/**
 * A copy's title ends "(fork of run N)" or "(rewind to run N)"; an older copy's ends "(fork)", or
 * lost it to the 160-character limit, and then only the mark says so.
 */
const COPY_SUFFIX = /\((?:fork|rewind)(?: (?:of|to) run \d+)?\)$/;

function titleSaysFork(title: string): boolean {
  return COPY_SUFFIX.test(title);
}

/**
 * The title a row is named by. A fork under its parent says whose it is, since only its place shows
 * that; another copy whose title lost its suffix says that it is one.
 */
function rowTitle(
  row: SidebarConversation,
  tree: TreeRow | undefined,
  t: ReturnType<typeof useT>,
): string {
  const { title } = row.job;
  if (tree?.parent) return t('sidebar.forkOf', { title, parent: tree.parent.row.job.title });
  return row.forked && !titleSaysFork(title) ? t('sidebar.forkedTitle', { title }) : title;
}

/**
 * A copied conversation's mark, before its title, where truncation cannot hide it. Hidden from
 * screen readers when the title already says so. A copy under its parent has none: its place says
 * it.
 */
function ForkMark({
  forked,
  title,
  tree,
}: {
  forked?: boolean;
  title: string;
  tree: TreeRow | undefined;
}) {
  const t = useT();
  if (!forked || tree?.parent) return null;
  return (
    <svg
      role="img"
      aria-label={t('sidebar.fork')}
      aria-hidden={titleSaysFork(title) ? 'true' : undefined}
      className="h-3 w-3 shrink-0 text-muted"
      viewBox="0 0 12 12"
      fill="none"
      stroke="currentColor"
      strokeWidth={1.2}
      strokeLinecap="round"
    >
      <circle cx="3" cy="2.5" r="1.25" />
      <circle cx="9" cy="2.5" r="1.25" />
      <circle cx="6" cy="9.5" r="1.25" />
      <path d="M3 3.75c0 2.5 3 2 3 4.5M9 3.75c0 2.5-3 2-3 4.5" />
    </svg>
  );
}

/**
 * A task under a project starts under the project's name; a row of a flat list at the list's edge.
 */
const ROW_INDENT = { flat: 'pl-2', project: 'pl-[26px]' } as const;

/**
 * The ink of a row: the current one is filled with a crimson bar at its edge (`ActiveRowBar`), a
 * stopped one steps back. A press changes the tint and not the scale: More's menu is drawn inside
 * the row at a fixed position. The hover tint is the wrapper's (`TaskRow`), so it holds over the
 * row's buttons.
 */
function rowTone(isActive: boolean, stopped: boolean): string {
  if (isActive) {
    return 'relative bg-surface-hover font-medium text-foreground active:bg-border';
  }
  return `${stopped ? 'text-muted' : 'text-foreground'} active:bg-border`;
}

/** The dot of a result to read: the row's own, or that of a fork its fold hides. */
function UnreadDot({ own, forks }: { own: boolean; forks: boolean }) {
  const t = useT();
  if (!own && !forks) return null;
  const label = t(own ? 'sidebar.unread' : 'sidebar.forkUnread');
  return (
    <span
      aria-label={label}
      title={label}
      className={`h-1.5 w-1.5 shrink-0 rounded-full bg-accent ${GIVES_WAY_TO_ACTIONS}`}
    />
  );
}

/** Pin (or Unpin) and Archive as buttons of the row, for a mouse. */
function RowQuickActions({
  pinned,
  pinDisabled,
  onPin,
  archiveDisabled,
  onArchive,
}: {
  pinned: boolean;
  pinDisabled: boolean;
  onPin: () => void;
  archiveDisabled: boolean;
  onArchive: () => void;
}) {
  const t = useT();
  const pinLabel = t(pinned ? 'sidebar.unpinTask' : 'sidebar.pinTask');
  return (
    <>
      <button
        type="button"
        tabIndex={-1}
        data-row-action
        aria-label={pinLabel}
        title={pinLabel}
        disabled={pinDisabled}
        onClick={onPin}
        className={ROW_QUICK_ACTION}
      >
        <PinIcon filled={pinned} />
      </button>
      <button
        type="button"
        tabIndex={-1}
        data-row-action
        aria-label={t('sidebar.archiveTask')}
        title={t('sidebar.archiveTask')}
        disabled={archiveDisabled}
        onClick={onArchive}
        className={ROW_QUICK_ACTION}
      >
        <ArchiveIcon name="archive" />
      </button>
    </>
  );
}

export interface RowActions {
  activeKey: string | null;
  isUnread: (row: SidebarConversation) => boolean;
  onRead: (row: SidebarConversation) => void;
  archiving: string | null;
  pinning: string | null;
  /** The row whose permanent deletion is being confirmed or sent. */
  deleting: string | null;
  /** Pin and Archive buttons are off: rows move under the pointer (`useRowGuard`). */
  held?: boolean;
  onArchive: (key: string, jobId: string, title: string) => void;
  onSetPinned: (key: string, jobId: string, pinned: boolean) => void;
  onDelete: (row: SidebarConversation) => void;
}
/** Which of a row's actions are off, because one of them is in flight. */
function rowActionsOff(row: SidebarConversation, { archiving, pinning, deleting }: RowActions) {
  const busy = archiving === row.key || pinning === row.key;
  const pin = busy || deleting === row.key;
  return { busy, pin, archive: row.archived || pin };
}
export function TaskRow({
  row,
  flat = false,
  query = '',
  search = false,
  reorderProps,
  tree,
  forks,
  ...actions
}: RowActions & {
  row: SidebarConversation;
  flat?: boolean;
  query?: string;
  search?: boolean;
  reorderProps?: SidebarReorderProps;
  /** Where the row stands among the forks of its list; absent in a list that is flat. */
  tree?: TreeRow;
  forks?: ForkOptions;
}) {
  const t = useT();
  const { activeKey, isUnread, onRead, held, onArchive, onSetPinned, onDelete } = actions;
  const { key, job } = row;
  const isActive = key === activeKey;
  const inProgress = isActiveConversationState(job.conversationState);
  const needsReview = useSessionReview(job);
  const status = useRowStatus(job);
  const statusId = useId();
  const [menuOpen, setMenuOpen] = useState(false);
  const off = rowActionsOff(row, actions);
  const press = useRowLongPress(() => {
    if (!off.busy) setMenuOpen(true);
  });
  const opening = useRowOpening(row, isActive);
  useEffect(() => {
    if (isActive && !inProgress) onRead(row);
  }, [isActive, inProgress, row, onRead]);
  const activity = activityLabel(row.lastActivityAt, Date.now(), t);
  const forksUnread = hiddenUnread(tree, activeKey, isUnread);
  const layout = parentLayout(tree, forks, activity, FADE_UNDER_ACTIONS);
  const pin = () => onSetPinned(key, job.id, !job.pinnedAt);
  const archive = () => onArchive(key, job.id, job.title);
  return (
    <div
      className="group relative rounded-md transition-colors hover:bg-surface-hover"
      aria-busy={off.busy}
      data-flip-key={taskFlipKey(key, search)}
      data-flip-under={taskFlipUnder(tree)}
      {...reorderProps}
    >
      <DropIndicator position={reorderProps?.['data-drop-position']} />
      <Link
        href={`/${job.id}`}
        // No prefetch: every route is dynamic and none has a `loading.tsx`, so it would fetch only
        // the route tree, one request per row in view.
        prefetch={false}
        {...press.handlers}
        onPointerEnter={opening.onPointerEnter}
        onPointerLeave={opening.onPointerLeave}
        onClick={(event) => {
          if (press.claimClick(event)) return;
          onRead(row);
          opening.open(event);
        }}
        aria-label={
          flat
            ? `${rowTitle(row, tree, t)} · ${projectTitle(job.repo, t)}${row.archived ? ` · ${t('sidebar.archived')}` : ''}`
            : rowTitle(row, tree, t)
        }
        aria-current={isActive ? 'page' : undefined}
        aria-describedby={needsReview ? undefined : statusId}
        data-search-result={search ? 'true' : undefined}
        title={`${projectTitle(job.repo, t)} · ${job.title}`}
        className={`ui-focus-ring flex min-h-[34px] w-full items-center rounded-md py-1 pr-2 text-left text-[13.5px] leading-5 transition-colors max-md:min-h-12 max-md:pr-12 [@media(pointer:coarse)]:min-h-12 [@media(pointer:coarse)]:select-none [@media(pointer:coarse)]:pr-12 [@media(pointer:coarse)]:[-webkit-touch-callout:none] ${ROW_INDENT[flat ? 'flat' : 'project']} ${rowTone(isActive, status === 'stopped')}`}
      >
        {isActive ? <ActiveRowBar /> : null}
        <span
          style={forkIndent(tree)}
          className={`flex min-w-0 flex-1 items-center gap-2 group-aria-busy:ui-pulse ${layout.fade}`}
        >
          <ForkMark forked={row.forked} title={job.title} tree={tree} />
          <span className={`min-w-0 flex-1 truncate ${layout.title}`}>
            <Highlight text={job.title} query={query} />
            <SessionReviewBadge shown={needsReview} className="block truncate text-[12px]" />
            {flat && (
              <span className="mt-0.5 block truncate text-[12px] font-normal text-secondary">
                <Highlight text={projectTitle(job.repo, t)} query={query} />
                {row.archived ? ` · ${t('sidebar.archived')}` : ''}
              </span>
            )}
          </span>
          {needsReview ? (
            REVIEW_MARK
          ) : (
            <FamilyStatusIcon
              tree={tree}
              forksUnread={forksUnread}
              job={job}
              since={row.lastActivityAt}
              id={statusId}
            />
          )}
          <UnreadDot own={!inProgress && !isActive && isUnread(row)} forks={forksUnread} />
          {activity && (
            <span
              aria-hidden="true"
              // One column for every row's time, so the times line up.
              className={`min-w-7 shrink-0 whitespace-nowrap text-right text-[12px] font-normal tabular-nums text-muted ${GIVES_WAY_TO_ACTIONS} max-md:hidden [@media(pointer:coarse)]:hidden ${layout.time}`}
            >
              {activity}
            </span>
          )}
        </span>
      </Link>
      <ForkChevron tree={tree} forks={forks} className={layout.chevron} describedBy={statusId} />
      <div className={`${ROW_ACTIONS} ${layout.actions}`}>
        <RowQuickActions
          pinned={Boolean(job.pinnedAt)}
          pinDisabled={held || off.pin}
          onPin={pin}
          archiveDisabled={held || off.archive}
          onArchive={archive}
        />
        <TaskRowMenu
          title={job.title}
          // Not held while its confirmation is open: focus goes back here when that closes.
          disabled={off.busy}
          open={menuOpen}
          onOpenChange={setMenuOpen}
          pinned={Boolean(job.pinnedAt)}
          pinDisabled={off.pin}
          onPin={pin}
          archiveDisabled={off.archive}
          onArchive={archive}
          onDelete={() => onDelete(row)}
          className={ROW_MORE}
        />
      </div>
    </div>
  );
}

export function ListStatus({
  loading,
  error,
  empty,
  more,
  onMore,
  onRetry,
  search = false,
  inset = false,
}: {
  loading: boolean;
  error: string | null;
  empty: boolean;
  more: boolean;
  onMore: () => void;
  onRetry: () => void;
  search?: boolean;
  /** Under a project: its lines start where the project's rows do. */
  inset?: boolean;
}) {
  const t = useT();
  const indent = `${ROW_INDENT[inset ? 'project' : 'flat']} pr-2`;
  return (
    <>
      {loading && (
        <p role="status" className={`${indent} py-2 text-[12px] text-muted`}>
          {t('common.loading')}
        </p>
      )}
      {error && (
        <ErrorText role="alert" className={`${indent} py-2 text-[12px]`}>
          {error}{' '}
          <button onClick={onRetry} className="underline">
            {t('sidebar.retry')}
          </button>
        </ErrorText>
      )}
      {!loading && !error && empty && (
        <p className={`${indent} py-2 text-[12px] text-secondary`}>
          {t(search ? 'sidebar.noMatches' : 'sidebar.noJobs')}
        </p>
      )}
      {more && (
        <button
          disabled={loading}
          onClick={onMore}
          className={`ui-focus-ring min-h-8 w-full rounded-lg ${indent} py-1.5 text-left text-[12px] text-secondary transition-colors hover:bg-surface-hover hover:text-foreground active:bg-border disabled:opacity-50 [@media(pointer:coarse)]:min-h-11`}
        >
          {t('sidebar.loadMore')}
        </button>
      )}
    </>
  );
}
export interface SidebarPinUpdate {
  row: SidebarConversation;
  refresh: number;
}
/** Keep a completed pin action visible until this particular list catches up. */
export function reconcileSidebarPins(
  rows: SidebarConversation[],
  updates: ReadonlyMap<string, SidebarPinUpdate>,
  loadedRefresh: number | null,
  includeMoved = false,
): SidebarConversation[] {
  const byKey = new Map(rows.map((row) => [row.key, row]));
  for (const [key, update] of updates) {
    if (loadedRefresh !== null && loadedRefresh >= update.refresh) continue;
    const row = byKey.get(key);
    if (row) byKey.set(key, { ...row, job: { ...row.job, pinnedAt: update.row.job.pinnedAt } });
    else if (includeMoved) byKey.set(key, update.row);
  }
  return [...byKey.values()];
}

export function ProjectFolder({
  repo,
  enabled,
  active,
  activeCount,
  expanded,
  onToggle,
  selected,
  userId,
  refresh,
  activityMoved,
  refreshKey,
  retryKey,
  managedRefresh,
  readPage,
  hiddenThreads,
  pinUpdates,
  registerRows,
  orderRows,
  taskReorder,
  forks,
  reorderProps,
  ...actions
}: RowActions & {
  repo: string;
  enabled: boolean;
  active: boolean;
  activeCount: number;
  expanded: boolean;
  onToggle: () => void;
  selected?: SidebarConversation;
  userId?: string;
  refresh: number;
  /** Bumped when only activity moved: the section reads its first page. */
  activityMoved: number;
  refreshKey?: string;
  retryKey?: number;
  managedRefresh: boolean;
  readPage: ConversationReader;
  hiddenThreads: Set<string>;
  pinUpdates: ReadonlyMap<string, SidebarPinUpdate>;
  registerRows: (rows: SidebarConversation[], loadedRefresh: number | null) => void;
  orderRows: (rows: SidebarConversation[]) => SidebarConversation[];
  taskReorder: (entry: TreeRow) => SidebarReorderProps;
  forks: ForkOptions;
  reorderProps: SidebarReorderProps;
}) {
  const t = useT();
  const list = useConversationList({
    repo,
    pinned: false,
    enabled: enabled && expanded,
    userId,
    refresh,
    reorder: activityMoved,
    refreshKey,
    retryKey,
    managedRefresh,
    readPage,
  });
  const [shown, setShown] = useState(15);
  useEffect(() => {
    registerRows(list.rows, list.loadedRefresh);
  }, [list.rows, list.loadedRefresh, registerRows]);
  const loaded = [...list.rows];
  if (selected && !selected.archived && !loaded.some((row) => row.key === selected.key))
    loaded.push(selected);
  const rows = orderRows(
    reconcileSidebarPins(loaded, pinUpdates, list.loadedRefresh, true)
      .filter(
        (row) =>
          row.job.repo === repo &&
          !row.job.pinnedAt &&
          !row.archived &&
          !hiddenThreads.has(row.key),
      )
      .sort(byRecentActivity),
  );
  const tree = useForkTree(rows, forks, actions.activeKey);
  // Keep pagination and loaded rows while settings replaces the chat sidebar or it is collapsed,
  // but unmount the rows themselves so hidden sessions do not keep polling.
  if (!enabled) return null;
  // The limit counts the rows drawn: a fork under its parent is one, a folded one is none.
  const selectedIndex = tree.findIndex(({ row }) => row.key === actions.activeKey);
  const visible = tree.slice(0, Math.max(shown, selectedIndex + 1));
  const listId = `project-${encodeURIComponent(repo)}`;
  return (
    <div data-flip-key={`project:${repo}`}>
      {/* A project is a heading for the rows under it, never painted as selected. The one that
          holds the current page has its chevron in the foreground ink. */}
      <div
        className="group relative flex items-center gap-0.5 rounded-md transition-colors hover:bg-surface-hover has-[[data-reorder-project]:active]:bg-border"
        {...reorderProps}
      >
        <DropIndicator position={reorderProps['data-drop-position']} />
        <button
          type="button"
          data-reorder-project
          draggable={Boolean(reorderProps.draggable)}
          aria-expanded={expanded}
          aria-controls={listId}
          aria-current={active ? 'true' : undefined}
          title={projectTitle(repo, t)}
          onClick={onToggle}
          className="ui-focus-ring flex min-h-[34px] min-w-0 flex-1 items-center gap-2 rounded-md py-1 pl-2 pr-1 text-left text-[13.5px] font-medium leading-5 text-foreground max-md:min-h-12 [@media(pointer:coarse)]:min-h-12"
        >
          <svg
            className={`h-2.5 w-2.5 shrink-0 transition-transform duration-snappy ease-spring-snappy ${active ? 'text-foreground' : 'text-muted'} ${expanded ? '' : '-rotate-90'}`}
            viewBox="0 0 10 10"
            fill="none"
            stroke="currentColor"
            strokeWidth="1.4"
            strokeLinecap="round"
            strokeLinejoin="round"
            aria-hidden="true"
          >
            <path d="m2.5 3.75 2.5 2.5 2.5-2.5" />
          </svg>
          <span className="min-w-0 flex-1 truncate">{projectLabel(repo, t)}</span>
          {!expanded && activeCount > 0 && (
            <span
              aria-label={t('sidebar.runningOrQueued', { count: activeCount })}
              className="h-3 w-3 shrink-0 animate-spin rounded-full border-[1.5px] border-muted/60 border-t-transparent motion-reduce:animate-none"
            />
          )}
        </button>
        <EagerLink
          href={`/?repo=${encodeURIComponent(repo)}`}
          draggable={reorderProps.draggable ? false : undefined}
          data-row-action
          aria-label={t('sidebar.newTaskIn', { project: projectLabel(repo, t) })}
          title={t('sidebar.newTaskIn', { project: projectLabel(repo, t) })}
          className={`${SIDEBAR_ROW_ICON_BUTTON} opacity-0 focus:opacity-100 group-hover:opacity-100 group-focus-within:opacity-100 max-md:h-11 max-md:w-11 max-md:opacity-100 [@media(pointer:coarse)]:opacity-100`}
        >
          <svg
            className="h-[15px] w-[15px]"
            viewBox="0 0 16 16"
            fill="none"
            stroke="currentColor"
            strokeWidth={1.4}
            strokeLinecap="round"
            aria-hidden="true"
          >
            <path d="M8 3.5v9M3.5 8h9" />
          </svg>
        </EagerLink>
      </div>
      {expanded && (
        // The rows fade and the projects below move as this opens and closes
        // (`useFlipRows`).
        <div id={listId} data-flip-group={repo} className="space-y-px">
          {visible.map((entry) => (
            <TaskRow
              key={entry.row.key}
              row={entry.row}
              tree={entry}
              forks={forks}
              {...actions}
              reorderProps={taskReorder(entry)}
            />
          ))}
          <ListStatus
            loading={list.showLoading}
            error={list.error}
            empty={!rows.length}
            inset
            more={tree.length > visible.length || Boolean(list.cursor)}
            onMore={() => {
              setShown((v) => v + 15);
              if (tree.length <= visible.length + 15) list.loadMore();
            }}
            onRetry={list.reload}
          />
        </div>
      )}
    </div>
  );
}
