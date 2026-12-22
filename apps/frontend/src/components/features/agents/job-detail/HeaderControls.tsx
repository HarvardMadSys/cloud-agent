'use client';

import { useLayoutEffect, useRef, useState, type ReactNode, type RefObject } from 'react';
import { useLocale, useT } from '@/components/providers';
import { useApplePlatform } from '@/components/features/settings/keyboardShortcutPreferences';
import { Tooltip } from '@/components/ui/Tooltip';
import {
  SLIDING_INDICATOR,
  SLIDING_STRIP,
  useSlidingIndicator,
} from '@/components/ui/useSlidingIndicator';
import { LOCALE_HTML_LANG } from '@/lib/i18n/locales';
import { shortcutAriaLabel, shortcutKeys } from '@/lib/keyboardShortcuts';
import { ActivityIcon } from '../conversation/ActivityWindow';
import { BoxesIcon } from '../conversation/SubagentPane';
import { changeCountLabel, useChangeCount } from '../workspace/changeCount';
import type { ActivityKind } from './JobActivityPane';
import type { JobDetailPanels } from './useJobDetailPanels';

// The controls of the task header's second row. Each has a place of its own
// that keeps its width whether the control shows or not, so nothing in the row
// moves under the pointer as the reader changes tabs or the run starts, makes
// changes and ends. The to-dos' toggle and Changes show from the start, with a
// count of zero, so the row has no empty place between two controls on Chat.

const VIEW_LABELS = {
  chat: 'jobPage.view.chat',
  trajectory: 'jobPage.view.trajectory',
  context: 'jobPage.view.context',
} as const;

/**
 * The view tabs: plain words, the open view in the foreground's ink with a
 * rule in the accent under it. Three boxed buttons read as controls, and these are places.
 * Every tab has the regular weight, so a tab keeps its width when it becomes
 * current. The rule is one element that slides from the tab left to the tab
 * opened (`useSlidingIndicator`); until it is placed, and in forced colours,
 * the current tab draws the rule itself.
 */
export function ViewTabs({ tab, setTab }: Pick<JobDetailPanels, 'tab' | 'setTab'>) {
  const t = useT();
  const { locale } = useLocale();
  // The labels' widths follow the language.
  const rule = useSlidingIndicator<HTMLElement>(tab, locale);
  return (
    <nav
      ref={rule.strip}
      aria-label={t('jobPage.views')}
      className={`agent-view-tabs flex shrink-0 items-center gap-4 text-[13px] ${SLIDING_STRIP}`}
    >
      {(['chat', 'trajectory', 'context'] as const).map((view) => (
        <button
          key={view}
          type="button"
          onClick={() => setTab(view)}
          aria-current={tab === view ? 'page' : undefined}
          className={`ui-focus-ring ui-press-wide relative min-h-9 rounded-sm capitalize after:absolute after:inset-x-0 after:bottom-0.5 after:h-[1.5px] after:rounded-full after:transition-colors [@media(pointer:coarse)]:min-h-11 ${
            tab === view
              ? 'text-foreground after:bg-accent group-data-[sliding]/strip:after:bg-transparent'
              : 'text-secondary after:bg-transparent hover:text-foreground'
          }`}
        >
          {t(VIEW_LABELS[view])}
        </button>
      ))}
      {/* 3.5px up from the tab's bottom edge: the rule's height and the 2px
          the tab's own rule keeps under it. */}
      <span
        ref={rule.indicator}
        aria-hidden="true"
        className={`${SLIDING_INDICATOR} -mt-[3.5px] h-[1.5px] bg-accent`}
      />
    </nav>
  );
}

// What takes focus: a control that is not disabled and not tabbed past.
const FOCUSABLE =
  'button:not(:disabled), a[href], input:not(:disabled), [tabindex]:not([tabindex="-1"])';

/** Whether a narrow header gives the control's place no room, so it cannot take focus. */
function placeless(control: HTMLElement): boolean {
  const slot = control.closest('.agent-conversation-slot');
  return slot !== null && getComputedStyle(slot).display === 'none';
}

/**
 * The control a place hands focus to when its own goes: the nearest one after
 * it in the header that shows, else the nearest one before it.
 */
function neighbour(place: HTMLElement): HTMLElement | undefined {
  const header = place.closest('header') ?? place.parentElement;
  if (!header) return undefined;
  const controls = [...header.querySelectorAll<HTMLElement>(FOCUSABLE)].filter(
    (control) =>
      !place.contains(control) &&
      !control.closest('[inert], [aria-hidden="true"]') &&
      !placeless(control),
  );
  const after = (control: HTMLElement) =>
    Boolean(place.compareDocumentPosition(control) & Node.DOCUMENT_POSITION_FOLLOWING);
  return controls.find(after) ?? controls.filter((control) => !after(control)).at(-1);
}

/**
 * Makes a hidden place's control `inert`, so neither the keyboard nor a screen
 * reader reaches it while it fades. Focus in it moves to its `neighbour`
 * first, not to the page.
 */
function useHiddenPlace(shown: boolean) {
  const place = useRef<HTMLDivElement>(null);
  const control = useRef<HTMLDivElement>(null);
  useLayoutEffect(() => {
    const wrapper = control.current;
    if (!wrapper || !place.current) return;
    if (shown) {
      wrapper.removeAttribute('inert');
      return;
    }
    if (wrapper.contains(document.activeElement)) neighbour(place.current)?.focus();
    wrapper.setAttribute('inert', '');
  }, [shown]);
  return { place, control };
}

/**
 * A place in the row for a control that comes and goes. It is as wide as the
 * widest of its control and `sizes`, which share its one grid cell and are
 * never seen, and it keeps that width while the control is hidden. The control
 * sits at the place's end and fades in or out over `--ui-duration-fast`, the
 * transition's default, with `--ui-ease`. A hidden one takes no pointer and is
 * `inert` at once (`useHiddenPlace`). A header too narrow to keep the place
 * gives none to a hidden control or an `empty` one, which is `data-shown`
 * false for both (`agent-conversation-slot` in `globals.css`).
 */
export function HeaderSlot({
  shown,
  empty = false,
  sizes = [],
  className = 'grid',
  children,
}: {
  shown: boolean;
  /** A shown control with nothing to count yet: a narrow header gives it no place. */
  empty?: boolean;
  /** Stand-ins for the widest the control gets, drawn invisibly. */
  sizes?: ReactNode[];
  /** How the place is displayed, and when it is kept: `grid` by default. */
  className?: string;
  children: ReactNode;
}) {
  const { place, control } = useHiddenPlace(shown);
  return (
    <div
      ref={place}
      data-shown={shown && !empty}
      className={`agent-conversation-slot ${className} shrink-0 items-center [&>*]:col-start-1 [&>*]:row-start-1`}
    >
      {sizes.map((size, index) => (
        <div key={index} aria-hidden="true" className="invisible flex">
          {size}
        </div>
      ))}
      <div
        ref={control}
        aria-hidden={shown ? undefined : true}
        className={`flex justify-end transition-[opacity,visibility] ${
          shown ? 'opacity-100' : 'pointer-events-none invisible opacity-0'
        }`}
      >
        {children}
      </div>
    </div>
  );
}

const CHANGES_BUTTON =
  'ui-focus-ring ui-press inline-flex min-h-9 items-center whitespace-nowrap rounded-lg px-2.5 py-1.5 text-[13px] font-medium text-gray-600 dark:text-gray-400 hover:bg-gray-100 dark:hover:bg-white/10 hover:text-gray-900 dark:hover:text-gray-100 [@media(pointer:coarse)]:min-h-11';
const CHANGES_COUNT = 'ml-1 rounded bg-gray-100 dark:bg-white/5 px-1.5 py-0.5 text-[12px]';
/** The widest count of hundreds, which the place is kept for. */
const WIDE_CHANGE_COUNT = 999;

/**
 * Changes opens the workspace's Git tab. It shows from the start, with a count
 * of zero until the turn changes a file: a kept place with nothing in it read
 * as a hole in the row. Its place is as wide as a count of hundreds, so the
 * controls before it stay put when the first file changes and as the count
 * grows. A place for a rounded count of thousands ("2.4K+") left a gap before
 * the word for every task with fewer; such a count widens the place instead.
 * Below 640px the header has no room for it, and a header below 34rem none to
 * keep for it before a file has changed (`agent-conversation-changes-slot`).
 */
export function ChangesSlot({ count, onOpen }: { count: number; onOpen: () => void }) {
  const t = useT();
  const { locale } = useLocale();
  const changes = useChangeCount(count);
  const sizes = [
    <span key="wide" className={CHANGES_BUTTON}>
      {t('jobPage.changes')}
      <span className={CHANGES_COUNT}>
        {changeCountLabel(WIDE_CHANGE_COUNT, LOCALE_HTML_LANG[locale])}
      </span>
    </span>,
  ];
  return (
    <HeaderSlot
      shown
      empty={count === 0}
      sizes={sizes}
      className="agent-conversation-changes-slot hidden sm:grid"
    >
      <Tooltip content={changes.title}>
        <button type="button" onClick={onOpen} className={CHANGES_BUTTON}>
          {t('jobPage.changes')}
          <span className={CHANGES_COUNT}>{changes.label}</span>
        </button>
      </Tooltip>
    </HeaderSlot>
  );
}

// Secondary, with a square for its icon: filled, it competed with the message
// box's send button.
const STOP_BUTTON =
  'ui-button ui-button-secondary min-h-9 whitespace-nowrap rounded-lg px-3 py-1.5 text-[13px] [@media(pointer:coarse)]:min-h-11';

/** Stop's face: its square, its word, and the Esc hint until it is pressed. */
function StopFace({ label, shortcut }: { label: string; shortcut: boolean }) {
  return (
    <>
      <span aria-hidden="true" className="h-2.5 w-2.5 shrink-0 rounded-[2px] bg-current" />
      {label}
      {shortcut ? (
        <kbd
          aria-hidden="true"
          className="agent-conversation-shortcut rounded bg-surface-muted px-1 text-[10px] text-muted ring-1 ring-inset ring-border"
        >
          Esc
        </kbd>
      ) : null}
    </>
  );
}

/**
 * Stop, while the shown turn's run is live. Its place is kept while no run is,
 * as wide as the wider of Stop and Stopping…, and the button fills it, so the
 * controls before it stay put when a run starts or ends and when Stop is
 * pressed. Below 42rem, where Stop drops its Esc hint, the place holds Stop
 * alone (`agent-conversation-stopping-size`): a phone's row has no room to
 * keep for Stopping…, which widens the button while the run stops.
 *
 * Once the run is over the button keeps the word it had: it is still seen while
 * its place fades, and Stop would read there as an offer to stop again.
 */
export function StopSlot({
  live,
  stopping,
  onStop,
}: {
  live: boolean;
  stopping: boolean;
  onStop: () => void;
}) {
  const t = useT();
  const [said, setSaid] = useState(stopping);
  if (live && said !== stopping) setSaid(stopping);
  const held = live ? stopping : said;
  const sizes = [
    <span key="stop" className={STOP_BUTTON}>
      <StopFace label={t('jobPage.stop')} shortcut />
    </span>,
    <span key="stopping" className={`agent-conversation-stopping-size ${STOP_BUTTON}`}>
      <StopFace label={t('jobPage.stopping')} shortcut={false} />
    </span>,
  ];
  return (
    <HeaderSlot shown={live} sizes={sizes}>
      {/* Held while it stops, not disabled: a browser takes focus from a
          disabled control, and it keeps focus here until its place hides. */}
      <button
        type="button"
        onClick={held ? undefined : onStop}
        aria-disabled={held || undefined}
        title={t('jobPage.stopTitle')}
        className={`${STOP_BUTTON} ui-button-held w-full`}
      >
        <StopFace label={t(held ? 'jobPage.stopping' : 'jobPage.stop')} shortcut={!held} />
      </button>
    </HeaderSlot>
  );
}

// A toggle with a count, borderless: filled while its list shows.
const COUNT_TOGGLE =
  'ui-focus-ring ui-press inline-flex h-9 shrink-0 items-center gap-1.5 rounded-lg px-2 text-[13px] font-medium tabular-nums [@media(pointer:coarse)]:h-11';
const TOGGLE_ON = 'bg-surface-hover text-foreground';
const TOGGLE_OFF = 'text-muted hover:bg-surface-hover hover:text-foreground';
/** A toggle's place is kept for counts of up to two digits. */
const WIDE_COUNT = '88';

/**
 * The way in to one of the shown turn's two lists, to-dos or subagents: its
 * mark and its count. Each list has its own, so the pane holds one at a time.
 */
export function ActivityToggle({
  kind,
  open,
  onToggle,
  toggleRef,
  count,
}: {
  kind: ActivityKind;
  open: boolean;
  onToggle: () => void;
  toggleRef?: RefObject<HTMLButtonElement>;
  count: string;
}) {
  const t = useT();
  const label = t(open ? 'jobPage.hideActivity' : 'jobPage.showActivity', {
    name: t(`activityWindow.name.${kind}`),
  });
  return (
    <Tooltip content={label}>
      <button
        ref={toggleRef}
        type="button"
        onClick={onToggle}
        aria-label={label}
        aria-expanded={open}
        aria-controls="job-activity-window"
        data-activity-toggle={kind}
        className={`${COUNT_TOGGLE} ${open ? TOGGLE_ON : TOGGLE_OFF}`}
      >
        {kind === 'todos' ? <ActivityIcon /> : <BoxesIcon />}
        {count}
      </button>
    </Tooltip>
  );
}

/**
 * The to-dos' toggle, on Chat from the start: "0/0" until the turn has
 * to-dos, when its list says there are none yet. Its place is kept for
 * counts of up to two digits ("88/88"), so the controls before it stay put
 * when the first to-do comes and on the other tabs. A count of three digits
 * widens the place by a few pixels, which moves nothing after it, since the
 * row keeps to its end, and can wrap a narrow row. A header below 42rem
 * gives it no place until the turn has to-dos, and then puts it before Stop,
 * so nothing after it moves (`agent-conversation-list-slot` in `globals.css`).
 */
export function TodosSlot({
  shown,
  empty,
  children,
}: {
  shown: boolean;
  empty: boolean;
  children: ReactNode;
}) {
  const size = (
    <span className={COUNT_TOGGLE}>
      <ActivityIcon />
      {`${WIDE_COUNT}/${WIDE_COUNT}`}
    </span>
  );
  return (
    <HeaderSlot
      shown={shown}
      empty={empty}
      sizes={[size]}
      className="agent-conversation-list-slot grid"
    >
      {children}
    </HeaderSlot>
  );
}

/**
 * The subagents' toggle, on Chat once the turn has subagents: the subagent
 * pane's beside a wide Chat, which has a border, and the list's elsewhere.
 * Its place is kept for either with a count of up to two digits, except in a
 * header below 42rem, which gives it none until the turn has subagents.
 */
export function SubagentsSlot({ shown, children }: { shown: boolean; children: ReactNode }) {
  const size = (
    <span className={`${COUNT_TOGGLE} border`}>
      <BoxesIcon />
      {WIDE_COUNT}
    </span>
  );
  return (
    <HeaderSlot shown={shown} sizes={[size]} className="agent-conversation-list-slot grid">
      {children}
    </HeaderSlot>
  );
}

/** Opens or closes the workspace beside the conversation, with its shortcut in the tooltip. */
export function WorkspaceToggle({
  workspaceOpen,
  toggleWorkspace,
  workspaceShortcut,
}: Pick<JobDetailPanels, 'workspaceOpen' | 'toggleWorkspace' | 'workspaceShortcut'>) {
  const t = useT();
  const apple = useApplePlatform();
  const label = t(workspaceOpen ? 'jobPage.closeWorkspace' : 'jobPage.openWorkspace');
  return (
    <Tooltip
      content={label}
      shortcut={workspaceShortcut ? shortcutKeys(workspaceShortcut, apple) : undefined}
    >
      <button
        type="button"
        onClick={toggleWorkspace}
        aria-label={label}
        aria-expanded={workspaceOpen}
        aria-controls="job-workspace-pane"
        aria-keyshortcuts={shortcutAriaLabel(workspaceShortcut, apple)}
        className={`ui-focus-ring ui-press inline-flex h-9 w-9 shrink-0 items-center justify-center rounded-lg [@media(pointer:coarse)]:h-11 [@media(pointer:coarse)]:w-11 ${
          workspaceOpen ? TOGGLE_ON : TOGGLE_OFF
        }`}
      >
        <svg
          aria-hidden="true"
          className="h-4 w-4"
          fill="none"
          viewBox="0 0 24 24"
          stroke="currentColor"
          strokeWidth={1.8}
        >
          <rect x="3.5" y="4" width="17" height="16" rx="2" />
          <path d="M14.5 4v16" />
        </svg>
      </button>
    </Tooltip>
  );
}
