'use client';

import {
  Fragment,
  useEffect,
  useLayoutEffect,
  useRef,
  useState,
  type ReactNode,
  type RefObject,
} from 'react';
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
import { UI_DURATION_ENTER_MS } from '@/lib/motion';
import { ActivityIcon } from '../conversation/ActivityWindow';
import { BoxesIcon } from '../conversation/SubagentPane';
import { changeCountLabel, useChangeCount } from '../workspace/changeCount';
import type { ActivityKind } from './JobActivityPane';
import type { JobDetailPanels } from './useJobDetailPanels';
import { usePrepareView } from './viewPreparation';

// The controls of the task header's second row. Each has a place that keeps its width whether the
// control shows or not, so nothing in the row moves under the pointer. The to-dos' toggle and
// Changes show from the start, so Chat's row has no empty place.

const VIEW_LABELS = {
  chat: 'jobPage.view.chat',
  trajectory: 'jobPage.view.trajectory',
  context: 'jobPage.view.context',
} as const;

/**
 * Every tab has the regular weight, so it keeps its width when it becomes current. Until the
 * sliding rule is placed, and in forced colours, the current tab draws the rule itself. Below 38rem
 * the tabs give up width so that the controls stay in their row: the space between them first, then
 * the ends of the longer words (`agent-view-tabs` in `globals.css`).
 */
export function ViewTabs({ tab, setTab }: Pick<JobDetailPanels, 'tab' | 'setTab'>) {
  const t = useT();
  const { locale } = useLocale();
  const prepare = usePrepareView();
  // The labels' widths follow the language.
  const rule = useSlidingIndicator<HTMLElement>(tab, locale);
  return (
    <nav
      ref={rule.strip}
      aria-label={t('jobPage.views')}
      className={`agent-view-tabs flex shrink-0 items-center text-[13px] ${SLIDING_STRIP}`}
    >
      {(['chat', 'trajectory', 'context'] as const).map((view, index) => (
        <Fragment key={view}>
          {index > 0 ? <span aria-hidden="true" className="agent-view-tabs-space w-4" /> : null}
          <button
            type="button"
            onPointerEnter={() => prepare(view)}
            onFocus={() => prepare(view)}
            onClick={() => setTab(view)}
            aria-current={tab === view ? 'page' : undefined}
            className={`ui-focus-ring ui-press-wide relative min-h-9 truncate rounded-sm capitalize after:absolute after:inset-x-0 after:bottom-0.5 after:h-[1.5px] after:rounded-full after:transition-colors [@media(pointer:coarse)]:min-h-11 ${
              tab === view
                ? 'text-foreground after:bg-accent group-data-[sliding]/strip:after:bg-transparent'
                : 'text-secondary after:bg-transparent hover:text-foreground'
            }`}
          >
            {t(VIEW_LABELS[view])}
          </button>
        </Fragment>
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

const FOCUSABLE =
  'button:not(:disabled), a[href], input:not(:disabled), [tabindex]:not([tabindex="-1"])';

/** Whether a narrow header gives the control's place no room, so it cannot take focus. */
function placeless(control: HTMLElement): boolean {
  const slot = control.closest('.agent-conversation-slot');
  return slot !== null && getComputedStyle(slot).display === 'none';
}

/**
 * The control a place hands focus to when its own goes: the nearest one after it in the header
 * that shows, else the nearest before it.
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
 * Makes a hidden place's control `inert` while it fades, and first moves focus in it to its
 * `neighbour`.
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
 * A place for a control that comes and goes, as wide as the widest of its control and `sizes`,
 * which share its grid cell. A header too narrow to keep the place gives none to a hidden control
 * or an `empty` one, nor to one `onComposer` (`agent-conversation-slot` in `globals.css`).
 */
export function HeaderSlot({
  shown,
  empty = false,
  onComposer = false,
  sizes = [],
  className = 'grid',
  children,
}: {
  shown: boolean;
  /** A shown control with nothing to count yet: a narrow header gives it no place. */
  empty?: boolean;
  /** The message box has the same control: a header below 34rem leaves this one out. */
  onComposer?: boolean;
  /** Stand-ins for the widest the control gets, drawn invisibly. */
  sizes?: ReactNode[];
  className?: string;
  children: ReactNode;
}) {
  const { place, control } = useHiddenPlace(shown);
  return (
    <div
      ref={place}
      data-shown={shown && !empty}
      data-on-composer={onComposer || undefined}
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

/** The count's place before there is one: as wide as a zero, which it often turns into. */
const CHANGES_UNCOUNTED = `${CHANGES_COUNT} before:invisible before:content-['0']`;

/**
 * Changes opens the workspace's Git tab. It shows from the start, with an empty badge until
 * `count` is known. Its place fits a count of hundreds; a wider count widens the place. Below
 * 34rem its place comes with the first changed file and is as wide as its count.
 */
export function ChangesSlot({
  count,
  failed = false,
  onOpen,
}: {
  count: number | undefined;
  /** The read that would have counted the files failed. */
  failed?: boolean;
  onOpen: () => void;
}) {
  const t = useT();
  const { locale } = useLocale();
  const changes = useChangeCount(count ?? 0);
  const known = count !== undefined;
  const sizes = [
    <span key="wide" className={`agent-conversation-changes-size ${CHANGES_BUTTON}`}>
      {t('jobPage.changes')}
      <span className={CHANGES_COUNT}>
        {changeCountLabel(WIDE_CHANGE_COUNT, LOCALE_HTML_LANG[locale])}
      </span>
    </span>,
  ];
  return (
    <HeaderSlot
      shown
      empty={!count}
      sizes={sizes}
      className="agent-conversation-changes-slot hidden sm:grid"
    >
      <Tooltip
        content={
          known ? changes.title : t(failed ? 'jobPage.changesUncounted' : 'jobPage.countingChanges')
        }
      >
        <button type="button" onClick={onOpen} className={CHANGES_BUTTON}>
          {t('jobPage.changes')}
          {known ? (
            <span className={CHANGES_COUNT}>{changes.label}</span>
          ) : (
            <span aria-hidden="true" className={CHANGES_UNCOUNTED} />
          )}
        </button>
      </Tooltip>
    </HeaderSlot>
  );
}

const STOP_BUTTON =
  'ui-button ui-button-secondary min-h-9 min-w-9 whitespace-nowrap rounded-lg px-3 py-1.5 text-[13px] [@media(pointer:coarse)]:min-h-11 [@media(pointer:coarse)]:min-w-11';

function StopFace({ label, shortcut }: { label: string; shortcut: boolean }) {
  return (
    <>
      <span aria-hidden="true" className="h-2.5 w-2.5 shrink-0 rounded-[2px] bg-current" />
      <span className="agent-conversation-stop-word">{label}</span>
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
 * Stop, while the shown turn's run is live. Its place is as wide as the wider of Stop and
 * Stopping…; below 42rem, Stop alone, and below 34rem its square alone.
 *
 * Once the run is over the button keeps the word it had while its place fades: Stop would read
 * there as an offer to stop again. Then it is Stop again, unseen: the hidden button still has its
 * place, and in a narrow header the wider word would take width from the view tabs.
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
  const button = useRef<HTMLButtonElement>(null);
  useEffect(() => {
    if (live || !said) return undefined;
    let shownAgain = false;
    const forget = () => {
      if (!shownAgain) setSaid(false);
    };
    // Longer than the fade, unless a busy page was late to draw the frame that started it.
    const timer = setTimeout(() => {
      const fades = button.current?.parentElement?.getAnimations?.() ?? [];
      if (fades.length === 0) forget();
      else void Promise.allSettled(fades.map((fade) => fade.finished)).then(forget);
    }, UI_DURATION_ENTER_MS);
    return () => {
      shownAgain = true;
      clearTimeout(timer);
    };
  }, [live, said]);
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
      {/* Held while it stops, not disabled: a browser takes focus from a disabled control. */}
      <button
        ref={button}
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

const COUNT_TOGGLE =
  'ui-focus-ring ui-press inline-flex h-9 shrink-0 items-center gap-1.5 rounded-lg px-2 text-[13px] font-medium tabular-nums [@media(pointer:coarse)]:h-11';
const TOGGLE_ON = 'bg-surface-hover text-foreground';
const TOGGLE_OFF = 'text-muted hover:bg-surface-hover hover:text-foreground';
/** A toggle's place is kept for counts of up to two digits. */
const WIDE_COUNT = '88';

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
 * The to-dos' toggle, on Chat from the start: "0/0" until the turn has to-dos. A header below 42rem
 * gives it no place until then, and puts it before Stop (`agent-conversation-list-slot`). One below
 * 34rem leaves it to the line on the message box, which has it too, unless that is not on the page.
 */
export function TodosSlot({
  shown,
  empty,
  onComposer,
  children,
}: {
  shown: boolean;
  empty: boolean;
  /** Whether the message box is on the page, with its line. */
  onComposer: boolean;
  children: ReactNode;
}) {
  const size = (
    <span className={`agent-conversation-list-size ${COUNT_TOGGLE}`}>
      <ActivityIcon />
      {`${WIDE_COUNT}/${WIDE_COUNT}`}
    </span>
  );
  return (
    <HeaderSlot
      shown={shown}
      empty={empty}
      onComposer={onComposer}
      sizes={[size]}
      className="agent-conversation-list-slot agent-conversation-todos-slot grid"
    >
      {children}
    </HeaderSlot>
  );
}

/**
 * The subagents' toggle: the subagent pane's beside a wide Chat, which has a border, and the
 * list's elsewhere.
 */
export function SubagentsSlot({ shown, children }: { shown: boolean; children: ReactNode }) {
  const size = (
    <span className={`agent-conversation-list-size ${COUNT_TOGGLE} border`}>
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
