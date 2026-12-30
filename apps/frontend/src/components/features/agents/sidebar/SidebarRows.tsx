import { StatusGlyph, type StatusMark } from '@/components/ui/StatusGlyph';
import { DisclosureChevron } from '@/components/ui/DisclosureChevron';
import Link from 'next/link';
import { useEffect, useId, useState, type ComponentProps, type HTMLAttributes } from 'react';
import { useT } from '@/components/providers';
import { Button } from '@/components/ui/Button';
import { isActiveConversationState } from '../conversationJob';
import { ArchiveIcon } from './ArchiveControls';
import { projectLabel, projectTitle } from './conversations';
import { ConversationStatusIcon, useRowState } from './ConversationStatusIcon';
import { hiddenUnread, useHiddenForks } from './hiddenForks';
import { ForkChevron, forkIndent, parentLayout } from './ForkChevron';
import { activityLabel } from './relativeTime';
import type { ConversationReader } from './sidebarReadQueue';
import type { TreeRow } from './sidebarTree';
import { useForkTree, type ForkOptions } from './useForkTree';
import { byRecentActivity } from './sidebarSort';
import { useConversationList, type SidebarConversation } from './useConversationList';
import { useSessionReview } from './useSessionReview';
import { PhoneRowWords, RowWords } from './RowWords';
import { SIDEBAR_ROW_ICON_BUTTON } from './sidebarIconButton';
import { PinIcon, TaskRowMenu } from './TaskRowMenu';
import { useRowLongPress } from './useRowLongPress';
import { useRowOpening } from './useRowOpening';
import { ActiveRowBar } from './ActiveRowBar';
import { taskFlipKey, taskFlipUnder } from './useSidebarRowMotion';
import { EagerLink } from '@/components/ui/EagerLink';
import { RetryNotice } from '@/components/ui/RetryNotice';
import { PlusIcon } from '@/components/ui/icons';
import { ShowMore } from '@/components/ui/ShowMore';
import { isNamedProject } from '@/lib/temporaryWorkspace';
import { MultiRepoProjectMark } from '../projects/ProjectIcons';
import { returnToPage } from '../sectionOpening';
import { onDemand } from '@/lib/onDemand';
import type { SidebarProject } from '../useAgentProjects';

type MenuProps = ComponentProps<typeof import('./ProjectFolderMenu').ProjectFolderMenu>;

// Only named folders need the project editor and its actions.
const ProjectFolderMenu = onDemand<MenuProps>(
  () => import('./ProjectFolderMenu').then((module) => module.ProjectFolderMenu),
  (_, { retry }) => (retry ? <RetryProjectMenu retry={retry} /> : null),
);

function RetryProjectMenu({ retry }: { retry: () => void }) {
  const t = useT();
  return (
    <Button data-row-action onClick={retry} title={t('common.partFailed')}>
      {t('common.retry')}
    </Button>
  );
}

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
  'opacity-0 group-[:not(:hover):not(:focus-within)]:transition-none focus:opacity-100 group-hover:opacity-100 group-focus-within:opacity-100';
/**
 * 32 px to hit, 28 px painted. Pin and Archive give up the 4 px of edge they share with the next
 * button, so the painted squares touch.
 */
const ROW_QUICK_ACTION = `${SIDEBAR_ROW_ICON_BUTTON} ${SHOWN_ON_HOVER} disabled:cursor-wait group-hover:disabled:opacity-60 group-focus-within:disabled:opacity-60 -mr-1 max-md:hidden [@media(pointer:coarse)]:hidden`;
const ROW_MORE = `${SIDEBAR_ROW_ICON_BUTTON} ${SHOWN_ON_HOVER} aria-disabled:cursor-wait group-hover:aria-disabled:opacity-60 group-focus-within:aria-disabled:opacity-60 max-md:h-11 max-md:w-11 max-md:opacity-100 max-md:aria-disabled:opacity-60 [@media(pointer:coarse)]:opacity-100 [@media(pointer:coarse)]:aria-disabled:opacity-60`;
/**
 * On a phone a row's menu opens by holding the row, so More is drawn only for a mouse and while it
 * has the keyboard's focus; a screen reader finds it at the row's end. It is painted over the mark.
 */
const PHONE_ROW_MORE = `${SIDEBAR_ROW_ICON_BUTTON} mr-1 h-11 w-11 bg-surface-hover opacity-0 pointer-events-none focus-visible:pointer-events-auto focus-visible:opacity-100 aria-disabled:cursor-wait [@media(hover:hover)]:group-hover:pointer-events-auto [@media(hover:hover)]:group-hover:opacity-100`;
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

/** How a row is drawn in a list beside the page and in a phone's. */
const LOOKS = {
  wide: {
    row: 'rounded-md',
    link: 'min-h-[34px] rounded-md py-1 pr-2 text-[13.5px] leading-5 max-md:min-h-12 max-md:pr-12 [@media(pointer:coarse)]:min-h-12 [@media(pointer:coarse)]:select-none [@media(pointer:coarse)]:pr-12 [@media(pointer:coarse)]:[-webkit-touch-callout:none]',
    news: '',
    more: ROW_MORE,
    chevron: '',
    Words: RowWords,
    Time: RowTime,
    Bar: ActiveRowBar,
    QuickActions: RowQuickActions,
  },
  phone: {
    // Tinted while its menu is open, as it was under the finger.
    row: 'rounded-[14px] has-[[role=menu]]:bg-surface-hover',
    link: 'min-h-[60px] rounded-[14px] py-2 pr-3 text-base leading-[22px] select-none [-webkit-touch-callout:none]',
    news: 'font-semibold',
    more: PHONE_ROW_MORE,
    chevron: 'compact:right-7',
    Words: PhoneRowWords,
    // In its second line.
    Time: () => null,
    // Its corners are too round for one: the fill says which task is open.
    Bar: () => null,
    QuickActions: () => null,
  },
};

/** The marks that ask something of the reader. */
const NEWS: readonly (StatusMark | null)[] = ['needsYou', 'failed', 'unread'];
const newsWeight = (mark: StatusMark | null, weight: string) => (NEWS.includes(mark) ? weight : '');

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
  /** Drawn for a phone (`LOOKS`). */
  phone?: boolean;
  activeKey: string | null;
  isUnread: (row: SidebarConversation) => boolean;
  onRead: (row: SidebarConversation, pressed?: boolean) => void;
  /** The rows with an archive or a pin that is not answered yet. */
  busyRows: readonly string[];
  /** The row whose permanent deletion is being confirmed or sent. */
  deleting: string | null;
  /** Pin and Archive buttons are off: rows move under the pointer (`useRowGuard`). */
  held?: boolean;
  onArchive: (key: string, jobId: string, title: string) => void;
  onSetPinned: (key: string, jobId: string, pinned: boolean, title: string) => void;
  onDelete: (row: SidebarConversation) => void;
}
function rowAriaLabel(
  row: SidebarConversation,
  tree: TreeRow | undefined,
  place: string | false,
  t: ReturnType<typeof useT>,
): string {
  const title = rowTitle(row, tree, t);
  return place ? `${title} · ${place}` : title;
}

/** The task's project, and that it is archived. `short`: without the owner of a repository. */
function RowPlace({
  row: { job, archived },
  short,
  query,
}: {
  row: SidebarConversation;
  short?: boolean;
  query: string;
}) {
  const t = useT();
  const name = short
    ? projectLabel(job.repo, t, job.projectName)
    : projectTitle(job.repo, t, job.projectName, job.repositories);
  return (
    <>
      <Highlight text={name} query={query} />
      {archived ? ` · ${t('sidebar.archived')}` : null}
    </>
  );
}

function RowTime({ activity, className }: { activity: string | null; className: string }) {
  if (!activity) return null;
  return (
    <span
      aria-hidden="true"
      // One column for every row's time, so the times line up.
      className={`min-w-7 shrink-0 whitespace-nowrap text-right text-[12px] font-normal tabular-nums text-muted ${GIVES_WAY_TO_ACTIONS} max-md:hidden [@media(pointer:coarse)]:hidden ${className}`}
    >
      {activity}
    </span>
  );
}

/** Which of a row's actions are off, because one of them is in flight. */
function rowActionsOff(row: SidebarConversation, { busyRows, deleting }: RowActions) {
  const busy = busyRows.includes(row.key);
  const pin = busy || deleting === row.key;
  return { busy, pin, archive: row.archived || pin };
}
export function TaskRow({
  row,
  flat = false,
  query = '',
  search = false,
  copy = false,
  reorderProps,
  tree,
  forks,
  ...actions
}: RowActions & {
  row: SidebarConversation;
  flat?: boolean;
  query?: string;
  search?: boolean;
  /** The task has a row of its own in another section, which is the one that moves. */
  copy?: boolean;
  reorderProps?: SidebarReorderProps;
  /** Where the row stands among the forks of its list; absent in a list that is flat. */
  tree?: TreeRow;
  forks?: ForkOptions;
}) {
  const t = useT();
  const { phone, activeKey, isUnread, onRead, held, onArchive, onSetPinned, onDelete } = actions;
  const look = LOOKS[phone ? 'phone' : 'wide'];
  const { key, job } = row;
  const isActive = key === activeKey;
  const inProgress = isActiveConversationState(job.conversationState);
  const needsReview = useSessionReview(job);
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
  const unread = !inProgress && !isActive && isUnread(row);
  const forksUnread = hiddenUnread(tree, activeKey, isUnread);
  const { forks: forksStatus, reads } = useHiddenForks(tree, { job, review: needsReview });
  const { status, mark, label } = useRowState(job, {
    review: needsReview,
    unread,
    forks: forksStatus,
    forksUnread,
    since: row.lastActivityAt,
  });
  const project = projectTitle(job.repo, t, job.projectName, job.repositories);
  // In a flat list the row says its project, and that it is archived.
  const place = row.archived ? `${project} · ${t('sidebar.archived')}` : project;
  const layout = parentLayout(tree, forks, activity, FADE_UNDER_ACTIONS);
  const pin = () => onSetPinned(key, job.id, !job.pinnedAt, job.title);
  const archive = () => onArchive(key, job.id, job.title);
  return (
    <div
      className={`group relative transition-colors hover:bg-surface-hover ${look.row}`}
      aria-busy={off.busy}
      data-flip-key={taskFlipKey(key, search || copy)}
      data-flip-under={taskFlipUnder(tree)}
      {...reorderProps}
    >
      <DropIndicator position={reorderProps?.['data-drop-position']} />
      <Link
        href={`/${job.id}`}
        // Not by the link, which would send one request per row in view: `useRowOpening` asks for
        // the route of the row the reader rests on.
        prefetch={false}
        {...press.handlers}
        {...opening.handlers}
        onClick={(event) => {
          if (press.claimClick(event)) return;
          onRead(row, true);
          opening.open(event);
        }}
        aria-label={rowAriaLabel(row, tree, flat && place, t)}
        aria-current={isActive ? 'page' : undefined}
        aria-describedby={statusId}
        data-search-result={search ? 'true' : undefined}
        // The status too: with a mouse, the row's buttons cover its mark.
        title={`${project} · ${job.title}\n${label}`}
        className={`ui-focus-ring flex w-full items-center text-left transition-colors ${look.link} ${ROW_INDENT[flat ? 'flat' : 'project']} ${rowTone(isActive, status === 'stopped')} ${newsWeight(mark, look.news)}`}
      >
        {isActive ? <look.Bar /> : null}
        <span
          style={forkIndent(tree)}
          className={`flex min-w-0 flex-1 items-center gap-2 group-aria-busy:ui-pulse ${layout.fade}`}
        >
          <ForkMark forked={row.forked} title={job.title} tree={tree} />
          <look.Words
            title={<Highlight text={job.title} query={query} />}
            status={status}
            review={needsReview}
            place={flat && <RowPlace row={row} short={!search && phone} query={query} />}
            activity={activity}
            className={layout.title}
          />
          {reads}
          <ConversationStatusIcon id={statusId} mark={mark} label={label} />
          <look.Time activity={activity} className={layout.time} />
        </span>
      </Link>
      <ForkChevron
        tree={tree}
        forks={forks}
        className={`${layout.chevron} ${look.chevron}`}
        describedBy={statusId}
      />
      <div className={`${ROW_ACTIONS} ${layout.actions}`}>
        <look.QuickActions
          pinned={Boolean(job.pinnedAt)}
          pinDisabled={held || off.pin}
          onPin={pin}
          archiveDisabled={held || off.archive}
          onArchive={archive}
        />
        <TaskRowMenu
          title={job.title}
          // Not held while its confirmation is open: focus goes back here when that closes.
          busy={off.busy}
          open={menuOpen}
          onOpenChange={setMenuOpen}
          pinned={Boolean(job.pinnedAt)}
          pinDisabled={off.pin}
          onPin={pin}
          archiveDisabled={off.archive}
          onArchive={archive}
          onDelete={() => onDelete(row)}
          className={look.more}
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
        <p role="status" className={`${indent} py-2 text-[12px] text-muted compact:text-[13px]`}>
          {t('common.loading')}
        </p>
      )}
      {error && (
        <RetryNotice
          layout="inline"
          className={`${indent} py-2 text-[12px] compact:text-[13px]`}
          message={error}
          onRetry={onRetry}
        />
      )}
      {!loading && !error && empty && (
        <p className={`${indent} py-2 text-[12px] text-secondary compact:text-[13px]`}>
          {t(search ? 'sidebar.noMatches' : 'sidebar.noJobs')}
        </p>
      )}
      {more && (
        <ShowMore
          look="row"
          busy={loading}
          onClick={onMore}
          className={`min-h-8 rounded-lg ${indent} py-1.5 text-[12px] ready:active:bg-border compact:min-h-11 compact:text-[13px]`}
        >
          {t('sidebar.loadMore')}
        </ShowMore>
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

function ProjectFolderHeader({
  label,
  fullTitle,
  folder,
  reloadProjects,
  active,
  expanded,
  listId,
  onToggle,
  reorderProps,
}: {
  label: string;
  fullTitle: string;
  folder: SidebarProject;
  reloadProjects: () => void;
  active: boolean;
  expanded: boolean;
  listId: string;
  onToggle: () => void;
  reorderProps: SidebarReorderProps;
}) {
  const t = useT();
  const { repo, repositories, active_count: activeCount } = folder;
  const named = isNamedProject(repo);
  const repoCount = named && repositories ? repositories.length : 0;
  return (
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
        title={fullTitle}
        onClick={onToggle}
        className="ui-focus-ring flex min-h-[34px] min-w-0 flex-1 items-center gap-2 rounded-md py-1 pl-2 pr-1 text-left text-[13.5px] font-medium leading-5 text-foreground max-md:min-h-12 [@media(pointer:coarse)]:min-h-12 compact:text-base"
      >
        <DisclosureChevron
          open={expanded}
          className={`-mx-0.5 ${active ? 'text-foreground' : 'text-muted'}`}
        />
        {named ? <MultiRepoProjectMark className="h-3.5 w-3.5 shrink-0 text-muted" /> : null}
        <span className="min-w-0 flex-1 truncate">{label}</span>
        {repoCount > 0 ? (
          <span className="shrink-0 rounded bg-surface px-1.5 py-0.5 text-[12px] font-normal tabular-nums text-secondary">
            {repoCount}
          </span>
        ) : null}
        {!expanded && activeCount > 0 ? (
          <span role="img" aria-label={t('sidebar.runningOrQueued', { count: activeCount })}>
            <StatusGlyph mark="running" />
          </span>
        ) : null}
      </button>
      {named && folder.project_id ? (
        <ProjectFolderMenu projectName={label} folder={folder} onChanged={reloadProjects} />
      ) : null}
      <EagerLink
        href={`/?repo=${encodeURIComponent(repo)}`}
        // The same page as New task's own, with the project in its query.
        onNavigate={() => returnToPage('/')}
        draggable={reorderProps.draggable ? false : undefined}
        data-row-action
        aria-label={t('sidebar.newTaskIn', { project: label })}
        title={t('sidebar.newTaskIn', { project: label })}
        className={`${SIDEBAR_ROW_ICON_BUTTON} opacity-0 focus:opacity-100 group-hover:opacity-100 group-focus-within:opacity-100 max-md:h-11 max-md:w-11 max-md:opacity-100 [@media(pointer:coarse)]:opacity-100`}
      >
        <PlusIcon />
      </EagerLink>
    </div>
  );
}

export function ProjectFolder({
  folder,
  reloadProjects,
  enabled,
  active,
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
  folder: SidebarProject;
  reloadProjects: () => void;
  enabled: boolean;
  active: boolean;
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
  hiddenThreads: ReadonlySet<string>;
  pinUpdates: ReadonlyMap<string, SidebarPinUpdate>;
  registerRows: (rows: SidebarConversation[], loadedRefresh: number | null) => void;
  orderRows: (rows: SidebarConversation[]) => SidebarConversation[];
  taskReorder: (entry: TreeRow) => SidebarReorderProps;
  forks: ForkOptions;
  reorderProps: SidebarReorderProps;
}) {
  const t = useT();
  const { repo, project_name: projectName, repositories } = folder;
  const label = projectLabel(repo, t, projectName);
  const fullTitle = projectTitle(repo, t, projectName, repositories);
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
      <ProjectFolderHeader
        label={label}
        fullTitle={fullTitle}
        folder={folder}
        reloadProjects={reloadProjects}
        active={active}
        expanded={expanded}
        listId={listId}
        onToggle={onToggle}
        reorderProps={reorderProps}
      />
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
