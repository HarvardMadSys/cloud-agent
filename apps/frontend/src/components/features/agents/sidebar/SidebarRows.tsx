import Link from 'next/link';
import { useEffect, useId, useState, type HTMLAttributes } from 'react';
import { useT } from '@/components/providers';
import { isActiveConversationState } from '../conversationJob';
import { projectLabel, projectTitle } from './conversations';
import { ConversationStatusIcon } from './ConversationStatusIcon';
import { activityLabel } from './relativeTime';
import type { ConversationReader } from './sidebarReadQueue';
import { useConversationList, type SidebarConversation } from './useConversationList';
import { useSessionReview } from './useSessionReview';
import { SessionReviewBadge } from './SessionReviewBadge';
import { PinIcon, TaskRowMenu } from './TaskRowMenu';
import { useRowLongPress } from './useRowLongPress';
import { useRowOpening } from './useRowOpening';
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
 * Mouse actions reveal on hover: Pin, Archive and More. In the narrow drawer
 * and on a touch screen More alone shows, always and touch-sized, so the
 * title keeps the row's width; its menu holds Pin and Archive there, and a
 * long press on the row opens it. Permanent deletion is in More's menu, never
 * a row's own button. A disabled action is dimmed only where it shows: a bare
 * `disabled:opacity-60` outranks `opacity-0`, and drew a hidden action over
 * the row's title and time (an archived row's Archive, or Pin and Archive
 * while a delete is being confirmed).
 */
const ROW_ACTION =
  'ui-focus-ring absolute top-1/2 flex h-7 w-7 -translate-y-1/2 items-center justify-center rounded-md text-muted transition-colors hover:bg-surface-hover hover:text-foreground focus:opacity-100 disabled:cursor-wait group-hover:disabled:opacity-60 group-focus-within:disabled:opacity-60 max-md:h-11 max-md:w-11 max-md:opacity-100 max-md:disabled:opacity-60 [@media(pointer:coarse)]:h-11 [@media(pointer:coarse)]:w-11 [@media(pointer:coarse)]:opacity-100 [@media(pointer:coarse)]:disabled:opacity-60';
/** Pin and Archive leave the row where More alone shows. */
const COMPACT_HIDDEN = 'max-md:hidden [@media(pointer:coarse)]:hidden';
/**
 * At rest an unpinned desktop row gives the timestamp its own flex item, so
 * only reserve space for actions on hover or focus. Keep the narrower padding
 * scoped to fine pointers because More always shows on touch.
 */
const DESKTOP_REST_PADDING =
  'md:[@media(pointer:fine)]:pr-2 md:[@media(pointer:fine)]:group-hover:pr-24 md:[@media(pointer:fine)]:group-focus-within:pr-24';

function rowEndPadding(pinned: boolean): string {
  return pinned ? 'pr-24' : `pr-24 ${DESKTOP_REST_PADDING}`;
}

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
 * A copied conversation's mark, before its title, where truncation cannot hide
 * it. Screen readers take the row's name from the link's `aria-label`, which
 * `rowTitle` gives "(Fork)" when the title lost its suffix; the mark is hidden
 * from them when the title already ends in "(fork)".
 */
function ForkMark({ forked, title }: { forked?: boolean; title: string }) {
  const t = useT();
  if (!forked) return null;
  return (
    <span
      aria-hidden={titleSaysFork(title) ? 'true' : undefined}
      className="mr-1 rounded border border-border px-1 text-xs font-normal text-muted"
    >
      {t('sidebar.fork')}
    </span>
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
  onArchive: (key: string, jobId: string, jobIds: string[]) => void;
  onSetPinned: (key: string, jobId: string, repo: string, pinned: boolean) => void;
  onDelete: (row: SidebarConversation) => void;
}
export function TaskRow({
  row,
  flat = false,
  query = '',
  search = false,
  reorderProps,
  activeKey,
  isUnread,
  onRead,
  archiving,
  pinning,
  deleting,
  onArchive,
  onSetPinned,
  onDelete,
}: RowActions & {
  row: SidebarConversation;
  flat?: boolean;
  query?: string;
  search?: boolean;
  reorderProps?: SidebarReorderProps;
}) {
  const t = useT();
  const { key, job, jobIds } = row;
  const isActive = key === activeKey;
  const { conversationState } = job;
  const inProgress = isActiveConversationState(conversationState);
  const review = useSessionReview(job);
  const statusId = useId();
  const [menuOpen, setMenuOpen] = useState(false);
  const menuDisabled = archiving === key || pinning === key;
  const pinDisabled = menuDisabled || deleting === key;
  const archiveDisabled = row.archived || pinDisabled;
  const press = useRowLongPress(() => {
    if (!menuDisabled) setMenuOpen(true);
  });
  const opening = useRowOpening(row, isActive);
  useEffect(() => {
    if (isActive && !inProgress) onRead(row);
  }, [isActive, inProgress, row, onRead]);
  // When the conversation last moved — the one thing that tells a dozen rows
  // with the same truncated title apart. A pinned row already has its pin
  // sitting in this corner, so it goes without.
  const activity = job.pinnedAt ? null : activityLabel(row.lastActivityAt, Date.now(), t);
  const endPadding = rowEndPadding(Boolean(job.pinnedAt));
  const pin = () => onSetPinned(key, job.id, job.repo, !job.pinnedAt);
  const archive = () => onArchive(key, job.id, jobIds);
  return (
    <div className="group relative" {...reorderProps}>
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
        className={`ui-focus-ring flex min-h-8 w-full items-center gap-2 rounded-lg py-1 pl-2 text-left text-[13px] transition-colors max-md:min-h-12 max-md:pr-12 [@media(pointer:coarse)]:min-h-12 [@media(pointer:coarse)]:select-none [@media(pointer:coarse)]:pr-12 [@media(pointer:coarse)]:[-webkit-touch-callout:none] ${endPadding} ${
          isActive
            ? 'bg-surface-raised font-medium text-foreground shadow-xs ring-1 ring-inset ring-border/80'
            : 'text-muted hover:bg-surface-hover hover:text-foreground'
        }`}
      >
        <span className="flex h-3 w-3 shrink-0 items-center justify-center">
          {review ? (
            <span
              aria-hidden="true"
              className="flex h-3.5 w-3.5 items-center justify-center rounded-full bg-status-warning/10 text-[10px] font-bold text-status-warning"
            >
              !
            </span>
          ) : (
            <ConversationStatusIcon job={job} since={row.lastActivityAt} id={statusId} />
          )}
        </span>
        <span className="min-w-0 flex-1 truncate">
          <ForkMark forked={row.forked} title={job.title} />
          <Highlight text={job.title} query={query} />
          <SessionReviewBadge review={review} className="block truncate text-[12px]" />
          {flat && (
            <span className="mt-0.5 block truncate text-[12px] font-normal text-muted">
              <Highlight text={projectTitle(job.repo, t)} query={query} />
              {row.archived ? ` · ${t('sidebar.archived')}` : ''}
            </span>
          )}
        </span>
        {!inProgress && !isActive && isUnread(row) ? (
          <span
            aria-label={t('sidebar.unread')}
            title={t('sidebar.unread')}
            className="h-1.5 w-1.5 shrink-0 rounded-full bg-status-info"
          />
        ) : null}
        {activity && (
          <span
            aria-hidden="true"
            className="shrink-0 whitespace-nowrap text-[12px] tabular-nums text-muted group-hover:hidden group-focus-within:hidden max-md:hidden [@media(pointer:coarse)]:hidden"
          >
            {activity}
          </span>
        )}
      </Link>
      <button
        type="button"
        aria-label={
          job.pinnedAt
            ? t('sidebar.unpin', { title: job.title })
            : t('sidebar.pin', { title: job.title })
        }
        aria-pressed={Boolean(job.pinnedAt)}
        aria-busy={pinning === key}
        title={job.pinnedAt ? t('sidebar.unpinTask') : t('sidebar.pinTask')}
        disabled={pinDisabled}
        onClick={pin}
        className={`${ROW_ACTION} right-[60px] ${COMPACT_HIDDEN} ${
          job.pinnedAt
            ? 'opacity-100 disabled:opacity-60'
            : 'opacity-0 group-hover:opacity-100 group-focus-within:opacity-100'
        } ${pinning === key ? 'motion-safe:animate-pulse' : ''}`}
      >
        <PinIcon filled={Boolean(job.pinnedAt)} />
      </button>
      <button
        type="button"
        aria-label={t('sidebar.archive', { title: job.title })}
        title={t('sidebar.archiveTask')}
        disabled={archiveDisabled}
        onClick={archive}
        className={`${ROW_ACTION} right-8 opacity-0 group-hover:opacity-100 group-focus-within:opacity-100 ${COMPACT_HIDDEN}`}
      >
        <svg
          className="h-4 w-4"
          viewBox="0 0 24 24"
          fill="none"
          stroke="currentColor"
          strokeWidth={1.8}
          aria-hidden="true"
        >
          <path
            d="M4 7.5h16m-14 0V20h12V7.5M5 4h14l1 3.5H4L5 4Zm5 7h4"
            strokeLinecap="round"
            strokeLinejoin="round"
          />
        </svg>
      </button>
      <TaskRowMenu
        title={job.title}
        // Not held while its confirmation is open: that is modal, and focus
        // goes back here when it closes, which a disabled button cannot take.
        disabled={menuDisabled}
        open={menuOpen}
        onOpenChange={setMenuOpen}
        pinned={Boolean(job.pinnedAt)}
        pinDisabled={pinDisabled}
        onPin={pin}
        archiveDisabled={archiveDisabled}
        onArchive={archive}
        onDelete={() => onDelete(row)}
        className={`${ROW_ACTION} right-1 opacity-0 group-hover:opacity-100 group-focus-within:opacity-100`}
      />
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
}: {
  loading: boolean;
  error: string | null;
  empty: boolean;
  more: boolean;
  onMore: () => void;
  onRetry: () => void;
  search?: boolean;
}) {
  const t = useT();
  return (
    <>
      {loading && (
        <p role="status" className="px-2 py-2 text-[12px] text-muted">
          {t('common.loading')}
        </p>
      )}
      {error && (
        <p role="alert" className="px-2 py-2 text-[12px] text-status-error">
          {error}{' '}
          <button onClick={onRetry} className="underline">
            {t('sidebar.retry')}
          </button>
        </p>
      )}
      {!loading && !error && empty && (
        <p className="px-2 py-2 text-[12px] text-muted">
          {t(search ? 'sidebar.noMatches' : 'sidebar.noJobs')}
        </p>
      )}
      {more && (
        <button
          disabled={loading}
          onClick={onMore}
          className="ui-focus-ring min-h-8 w-full rounded-lg px-2 py-1.5 text-left text-[12px] text-muted transition-colors hover:bg-surface-hover hover:text-foreground disabled:opacity-50 [@media(pointer:coarse)]:min-h-11"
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
  // Keep pagination and loaded rows while settings replaces the chat sidebar.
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
    <div className="mt-1.5">
      {/* A folder is a heading for the rows under it, not a destination, so it
          is never painted as selected: the selected row is inside it. The one
          it contains is told apart by weight and an accent folder icon, which
          still reads when the folder is collapsed. */}
      <div
        className="group relative flex items-center gap-0.5 rounded-lg transition-colors hover:bg-surface-hover"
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
          className={`ui-focus-ring flex min-h-8 min-w-0 flex-1 items-center gap-2 rounded-lg py-1 pl-2 pr-1 text-left text-[13px] font-medium max-md:min-h-12 [@media(pointer:coarse)]:min-h-12 ${active ? 'text-foreground' : 'text-muted hover:text-foreground'}`}
        >
          <svg
            className={`h-3 w-3 shrink-0 text-muted transition-transform ${expanded ? 'rotate-90' : ''}`}
            viewBox="0 0 24 24"
            fill="none"
            stroke="currentColor"
            strokeWidth="2"
            aria-hidden="true"
          >
            <path d="m9 6 6 6-6 6" />
          </svg>
          <svg
            className={`h-4 w-4 shrink-0 ${active ? 'text-accent' : 'text-muted'}`}
            viewBox="0 0 24 24"
            fill="none"
            stroke="currentColor"
            strokeWidth="1.8"
            aria-hidden="true"
          >
            <path d="M3 7.5A1.5 1.5 0 0 1 4.5 6h4l2 2.5h7A1.5 1.5 0 0 1 19 10v7a1.5 1.5 0 0 1-1.5 1.5h-13A1.5 1.5 0 0 1 3 17V7.5Z" />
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
          className="ui-focus-ring mr-0.5 flex h-9 w-9 shrink-0 items-center justify-center rounded-lg text-muted opacity-0 transition-colors hover:bg-surface-hover hover:text-foreground focus:opacity-100 group-hover:opacity-100 group-focus-within:opacity-100 max-md:h-11 max-md:w-11 max-md:opacity-100 [@media(pointer:coarse)]:h-11 [@media(pointer:coarse)]:w-11 [@media(pointer:coarse)]:opacity-100"
        >
          <svg
            className="h-3.5 w-3.5"
            viewBox="0 0 24 24"
            fill="none"
            stroke="currentColor"
            strokeWidth={2}
            strokeLinecap="round"
            aria-hidden="true"
          >
            <path d="M12 5v14M5 12h14" />
          </svg>
        </Link>
      </div>
      {expanded && (
        <div id={listId} className="ml-[15px] mt-1 space-y-1 border-l border-border/80 pl-2">
          {visible.map((row) => (
            <TaskRow key={row.key} row={row} {...actions} reorderProps={taskReorder(rows, row)} />
          ))}
          <ListStatus
            loading={list.showLoading}
            error={list.error}
            empty={!rows.length}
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
