import Link from 'next/link';
import { useEffect, useId, useState, type HTMLAttributes } from 'react';
import { useT } from '@/components/providers';
import { isActiveConversationState } from '../conversationJob';
import { ArchiveIcon } from './ArchiveControls';
import { projectLabel, projectTitle } from './conversations';
import { ConversationStatusIcon, useRowStatus } from './ConversationStatusIcon';
import { activityLabel } from './relativeTime';
import type { ConversationReader } from './sidebarReadQueue';
import { useConversationList, type SidebarConversation } from './useConversationList';
import { useSessionReview } from './useSessionReview';
import { SessionReviewBadge } from './SessionReviewBadge';
import { SIDEBAR_ICON_BUTTON } from './sidebarIconButton';
import { PinIcon, TaskRowMenu } from './TaskRowMenu';
import { useRowLongPress } from './useRowLongPress';
import { useRowOpening } from './useRowOpening';
import { ActiveRowBar } from './ActiveRowBar';
import { taskFlipKey } from './useSidebarRowMotion';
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
 * A row's actions are Pin (or Unpin), Archive and More, whose menu holds the
 * same two and permanent deletion. With a mouse the three show on hover or
 * focus, over the row's time, and never narrow the title: the time, the state
 * mark and the unread dot keep their places, hidden (`GIVES_WAY_TO_ACTIONS`),
 * and the end of the row fades out under them (`FADE_UNDER_ACTIONS`). Pin and
 * Archive are for the pointer only: the keyboard reaches both through More,
 * so a row stays two tab stops. In the narrow drawer and on a touch screen
 * there is room for one button: More always shows, touch-sized, beside the
 * title, and a long press on the row opens its menu. A disabled button is
 * dimmed only where it shows: a bare `disabled:opacity-60` outranks
 * `opacity-0`, and drew a hidden button over the row's title and time.
 *
 * The buttons fade in (the icon button eases its opacity) and leave at once:
 * the time and the state mark come back the moment the pointer leaves, and a
 * button still fading out would be drawn over them.
 */
const SHOWN_ON_HOVER =
  'opacity-0 group-[:not(:hover):not(:focus-within)]:transition-none focus:opacity-100 group-hover:opacity-100 group-focus-within:opacity-100 disabled:cursor-wait group-hover:disabled:opacity-60 group-focus-within:disabled:opacity-60';
/**
 * Each is the sidebar's one icon button: 32 px to hit, 28 px painted. Pin and
 * Archive give up the 4 px of unpainted edge they share with the next button,
 * so the three painted squares touch.
 */
const ROW_QUICK_ACTION = `${SIDEBAR_ICON_BUTTON} ${SHOWN_ON_HOVER} -mr-1 max-md:hidden [@media(pointer:coarse)]:hidden`;
const ROW_MORE = `${SIDEBAR_ICON_BUTTON} ${SHOWN_ON_HOVER} max-md:h-11 max-md:w-11 max-md:opacity-100 max-md:disabled:opacity-60 [@media(pointer:coarse)]:opacity-100 [@media(pointer:coarse)]:disabled:opacity-60`;
/**
 * The buttons' place at the end of the row. It is not moved with a transform:
 * More's menu is drawn inside it at a fixed position, which a transformed
 * ancestor would re-anchor.
 */
const ROW_ACTIONS = 'absolute inset-y-0 right-0 flex items-center';
/**
 * Where the actions show only on hover or focus, the row's content fades to
 * nothing under them: clear for the 80 px the three buttons cover past the
 * row's padding, then solid 16 px further in.
 */
const GIVES_WAY_TO_ACTIONS =
  'md:[@media(pointer:fine)]:group-hover:invisible md:[@media(pointer:fine)]:group-focus-within:invisible';
const FADE_UNDER_ACTIONS =
  'md:[@media(pointer:fine)]:group-hover:[mask-image:linear-gradient(to_left,transparent_5rem,#000_6rem)] md:[@media(pointer:fine)]:group-focus-within:[mask-image:linear-gradient(to_left,transparent_5rem,#000_6rem)]';

/**
 * Whether a copied conversation's title still says it is a copy. A source
 * title near the 160-character limit loses the "(fork)" suffix when it is
 * copied, and then only the mark says so.
 */
function titleSaysFork(title: string): boolean {
  return title.endsWith('(fork)');
}

/** The title a row is named by: a copy whose title lost its suffix says so. */
function rowTitle(row: SidebarConversation, t: ReturnType<typeof useT>): string {
  const { title } = row.job;
  return row.forked && !titleSaysFork(title) ? t('sidebar.forkedTitle', { title }) : title;
}

/**
 * A copied conversation's mark, a fork glyph before its title, where
 * truncation cannot hide it. Screen readers take the row's name from the
 * link's `aria-label`, which `rowTitle` gives "(Fork)" when the title lost its
 * suffix; the mark is hidden from them when the title already ends in
 * "(fork)".
 */
function ForkMark({ forked, title }: { forked?: boolean; title: string }) {
  const t = useT();
  if (!forked) return null;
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
 * Where a row's text starts. A task under a project starts under the project's
 * name, past its chevron; a row of a flat list starts at the list's edge.
 */
const ROW_INDENT = { flat: 'pl-2', project: 'pl-[26px]' } as const;

/**
 * The ink of a row: the current one is filled and carries a short crimson bar
 * at its leading edge (`ActiveRowBar`), a stopped one steps back. Pressed, a row takes the
 * tint one step past its hover. It is not scaled: More's menu is drawn inside
 * the row at a fixed position.
 */
function rowTone(isActive: boolean, stopped: boolean): string {
  if (isActive) {
    return 'relative bg-surface-hover font-medium text-foreground active:bg-border';
  }
  return `${stopped ? 'text-muted' : 'text-foreground'} hover:bg-surface-hover active:bg-border`;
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
  /** Rows are still moving under the pointer after an archive (`useRowGuard`). */
  held?: boolean;
  onArchive: (key: string, jobId: string, jobIds: string[]) => void;
  onSetPinned: (key: string, jobId: string, repo: string, pinned: boolean) => void;
  onDelete: (row: SidebarConversation) => void;
}
/** Which of a row's actions are off: while one is in flight, or rows move under the pointer. */
function rowActionsOff(
  row: SidebarConversation,
  { archiving, pinning, deleting, held }: RowActions,
) {
  const busy = archiving === row.key || pinning === row.key;
  const more = busy || Boolean(held);
  const pin = more || deleting === row.key;
  return { busy, more, pin, archive: row.archived || pin };
}
export function TaskRow({
  row,
  flat = false,
  query = '',
  search = false,
  reorderProps,
  ...actions
}: RowActions & {
  row: SidebarConversation;
  flat?: boolean;
  query?: string;
  search?: boolean;
  reorderProps?: SidebarReorderProps;
}) {
  const t = useT();
  const { activeKey, isUnread, onRead, onArchive, onSetPinned, onDelete } = actions;
  const { key, job, jobIds } = row;
  const isActive = key === activeKey;
  const { conversationState } = job;
  const inProgress = isActiveConversationState(conversationState);
  const review = useSessionReview(job);
  const status = useRowStatus(job);
  const statusId = useId();
  const [menuOpen, setMenuOpen] = useState(false);
  const off = rowActionsOff(row, actions);
  const press = useRowLongPress(() => {
    if (!off.more) setMenuOpen(true);
  });
  const opening = useRowOpening(row, isActive);
  useEffect(() => {
    if (isActive && !inProgress) onRead(row);
  }, [isActive, inProgress, row, onRead]);
  // When the conversation last moved — the one thing that tells a dozen rows
  // with the same truncated title apart.
  const activity = activityLabel(row.lastActivityAt, Date.now(), t);
  const pin = () => onSetPinned(key, job.id, job.repo, !job.pinnedAt);
  const archive = () => onArchive(key, job.id, jobIds);
  return (
    // While its Pin or Archive is in flight the row is busy, and its content
    // pulses; its buttons are disabled meanwhile.
    <div
      className="group relative"
      aria-busy={off.busy}
      data-flip-key={taskFlipKey(key, search)}
      {...reorderProps}
    >
      <DropIndicator position={reorderProps?.['data-drop-position']} />
      <Link
        href={`/${job.id}`}
        // No prefetch. Every route is dynamic and none has a `loading.tsx`, so
        // it would fetch only the route tree: no data and none of the page's
        // JavaScript, for a request to the web server per row in view.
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
            ? `${rowTitle(row, t)} · ${projectTitle(job.repo, t)}${row.archived ? ` · ${t('sidebar.archived')}` : ''}`
            : rowTitle(row, t)
        }
        aria-current={isActive ? 'page' : undefined}
        aria-describedby={review ? undefined : statusId}
        data-search-result={search ? 'true' : undefined}
        title={`${projectTitle(job.repo, t)} · ${job.title}`}
        className={`ui-focus-ring flex min-h-[34px] w-full items-center rounded-md py-1 pr-2 text-left text-[13.5px] leading-5 transition-colors max-md:min-h-12 max-md:pr-12 [@media(pointer:coarse)]:min-h-12 [@media(pointer:coarse)]:select-none [@media(pointer:coarse)]:pr-12 [@media(pointer:coarse)]:[-webkit-touch-callout:none] ${ROW_INDENT[flat ? 'flat' : 'project']} ${rowTone(isActive, status === 'stopped')}`}
      >
        {isActive ? <ActiveRowBar /> : null}
        <span
          className={`flex min-w-0 flex-1 items-center gap-2 group-aria-busy:ui-pulse ${FADE_UNDER_ACTIONS}`}
        >
          <ForkMark forked={row.forked} title={job.title} />
          <span className="min-w-0 flex-1 truncate">
            <Highlight text={job.title} query={query} />
            <SessionReviewBadge review={review} className="block truncate text-[12px]" />
            {flat && (
              <span className="mt-0.5 block truncate text-[12px] font-normal text-secondary">
                <Highlight text={projectTitle(job.repo, t)} query={query} />
                {row.archived ? ` · ${t('sidebar.archived')}` : ''}
              </span>
            )}
          </span>
          {/* What is not ordinary about the row sits at its end, before the
              time: a finished task carries no mark at all. */}
          {review ? (
            <span
              aria-hidden="true"
              className="flex h-3.5 w-3.5 shrink-0 items-center justify-center rounded-full bg-status-warning/10 text-[10px] font-bold text-status-warning"
            >
              !
            </span>
          ) : (
            <ConversationStatusIcon job={job} since={row.lastActivityAt} id={statusId} />
          )}
          {!inProgress && !isActive && isUnread(row) ? (
            <span
              aria-label={t('sidebar.unread')}
              title={t('sidebar.unread')}
              className={`h-1.5 w-1.5 shrink-0 rounded-full bg-accent ${GIVES_WAY_TO_ACTIONS}`}
            />
          ) : null}
          {activity && (
            <span
              aria-hidden="true"
              // One column for every row's time, so the times line up; a date
              // or a longer word widens its own row only.
              className={`min-w-7 shrink-0 whitespace-nowrap text-right text-[12px] font-normal tabular-nums text-muted ${GIVES_WAY_TO_ACTIONS} max-md:hidden [@media(pointer:coarse)]:hidden`}
            >
              {activity}
            </span>
          )}
        </span>
      </Link>
      <div className={ROW_ACTIONS}>
        <RowQuickActions
          pinned={Boolean(job.pinnedAt)}
          pinDisabled={off.pin}
          onPin={pin}
          archiveDisabled={off.archive}
          onArchive={archive}
        />
        <TaskRowMenu
          title={job.title}
          // Not held while its confirmation is open: that is modal, and focus
          // goes back here when it closes, which a disabled button cannot take.
          disabled={off.more}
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
  enabled = true,
  active,
  activeCount,
  expanded,
  onToggle,
  initial,
  selected,
  userId,
  refresh,
  activityMoved = 0,
  refreshKey,
  retryKey,
  managedRefresh = false,
  readPage,
  hiddenThreads,
  pinUpdates,
  registerRows,
  orderRows,
  taskReorder,
  reorderProps,
  ...actions
}: RowActions & {
  repo: string;
  enabled?: boolean;
  active: boolean;
  activeCount: number;
  expanded: boolean;
  onToggle: () => void;
  initial: SidebarConversation[];
  selected?: SidebarConversation;
  userId?: string;
  refresh: number;
  /** Bumped when only activity moved: the section reads its first page. */
  activityMoved?: number;
  refreshKey?: string;
  retryKey?: number;
  managedRefresh?: boolean;
  readPage?: ConversationReader;
  hiddenThreads: Set<string>;
  pinUpdates?: ReadonlyMap<string, SidebarPinUpdate>;
  registerRows: (rows: SidebarConversation[], loadedRefresh: number | null) => void;
  orderRows: (rows: SidebarConversation[]) => SidebarConversation[];
  taskReorder: (rows: SidebarConversation[], row: SidebarConversation) => SidebarReorderProps;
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
  // Keep pagination and loaded rows while settings replaces the chat sidebar,
  // or while it is collapsed: shown again, it draws them and refreshes quietly.
  // Unmount the rows themselves so hidden sessions do not keep polling reviews.
  if (!enabled) return null;
  const byKey = new Map(initial.map((row) => [row.key, row]));
  for (const row of list.rows) byKey.set(row.key, row);
  if (selected && !selected.archived && !byKey.has(selected.key)) byKey.set(selected.key, selected);
  const rows = orderRows(
    reconcileSidebarPins([...byKey.values()], pinUpdates ?? new Map(), list.loadedRefresh, true)
      .filter(
        (row) =>
          row.job.repo === repo &&
          !row.job.pinnedAt &&
          !row.archived &&
          !hiddenThreads.has(row.key),
      )
      .sort(
        (a, b) =>
          (Date.parse(b.lastActivityAt ?? '') || 0) - (Date.parse(a.lastActivityAt ?? '') || 0),
      ),
  );
  const selectedIndex = rows.findIndex((row) => row.key === actions.activeKey);
  const visible = rows.slice(0, Math.max(shown, selectedIndex + 1));
  const listId = `project-${encodeURIComponent(repo)}`;
  return (
    <div data-flip-key={`project:${repo}`}>
      {/* A project is a heading for the rows under it, not a destination, so
          it is never painted as selected: the selected row is inside it. The
          one that holds the current page has its chevron in the foreground
          ink, which still reads when the project is collapsed. A press on
          the heading steps its tint, and one on its New task button does
          not: that button answers for itself. */}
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
        <Link
          href={`/?repo=${encodeURIComponent(repo)}`}
          draggable={reorderProps.draggable ? false : undefined}
          data-row-action
          aria-label={t('sidebar.newTaskIn', { project: projectLabel(repo, t) })}
          title={t('sidebar.newTaskIn', { project: projectLabel(repo, t) })}
          className={`${SIDEBAR_ICON_BUTTON} opacity-0 focus:opacity-100 group-hover:opacity-100 group-focus-within:opacity-100 max-md:h-11 max-md:w-11 max-md:opacity-100 [@media(pointer:coarse)]:opacity-100`}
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
        </Link>
      </div>
      {expanded && (
        // The rows fade and the projects below move as this opens and closes
        // (`useFlipRows`).
        <div id={listId} data-flip-group={repo} className="space-y-px">
          {visible.map((row) => (
            <TaskRow key={row.key} row={row} {...actions} reorderProps={taskReorder(rows, row)} />
          ))}
          <ListStatus
            loading={list.showLoading}
            error={list.error}
            empty={!rows.length}
            inset
            more={rows.length > visible.length || Boolean(list.cursor)}
            onMore={() => {
              setShown((v) => v + 15);
              if (rows.length <= visible.length + 15) list.loadMore();
            }}
            onRetry={list.reload}
          />
        </div>
      )}
    </div>
  );
}
