'use client';

import Link from 'next/link';
import {
  useCallback,
  useEffect,
  useId,
  useLayoutEffect,
  useRef,
  useState,
  type ReactNode,
} from 'react';
import { useT } from '@/components/providers';
import { BackIcon } from '@/components/ui/icons';
import { SCROLL_AREA } from '@/components/ui/ScrollArea';
import { PaneResizer } from '../PaneResizer';
import { SectionLink } from '../SectionLink';
import type { ResizablePane } from '../useResizablePane';
import { AccountMenu } from './AccountMenu';
import { ActiveRowBar, ActiveRowSlide } from './ActiveRowBar';
import { SIDEBAR_SECTION_LABEL, SidebarBrand } from './SidebarBrand';

// The navigation that takes the task list's place: My settings' pages and the admin sections.

/** How much of the list a fade covers (`h-8`), kept clear of the current page's row. */
const FADE_PX = 32;
/** Over the current row's bar (`ActiveRowBar`), which stands over the rows. */
const FADE = 'pointer-events-none absolute inset-x-0 z-[2] h-8 from-surface-muted';

/**
 * The pages. Their rows are lower in a low window (`low`, `lower`), so that all are in sight; the
 * list scrolls only where that is not enough. An end with more past it then fades, with an arrow at
 * the lower one, and the current page's row is brought clear of the fades.
 */
function PageList({
  label,
  lang,
  current,
  children,
}: {
  label: string;
  lang?: string;
  current: string | null;
  children: ReactNode;
}) {
  const list = useRef<HTMLElement>(null);
  const [more, setMore] = useState({ above: false, below: false });
  const measure = useCallback(() => {
    const element = list.current;
    if (!element) return;
    // A pixel of slack: a zoomed page can leave a fraction of one to scroll.
    const above = element.scrollTop > 1;
    const below = element.scrollHeight - element.clientHeight - element.scrollTop > 1;
    setMore((shown) => (shown.above === above && shown.below === below ? shown : { above, below }));
  }, []);
  useEffect(() => {
    const element = list.current;
    if (!element) return undefined;
    measure();
    if (typeof ResizeObserver === 'undefined') return undefined;
    const observer = new ResizeObserver(measure);
    observer.observe(element);
    return () => observer.disconnect();
  }, [measure]);
  // Before the bar starts for that row (`ActiveRowSlide`), which reads where the row is.
  useLayoutEffect(() => {
    const element = list.current;
    const row = element?.querySelector('[aria-current="page"]');
    if (!element || !row) return;
    // The list alone is scrolled: `scrollIntoView` would also move a drawer sliding in.
    const view = element.getBoundingClientRect();
    const { top, bottom } = row.getBoundingClientRect();
    if (bottom > view.bottom - FADE_PX) element.scrollTop += bottom - view.bottom + FADE_PX;
    else if (top < view.top + FADE_PX) element.scrollTop -= view.top + FADE_PX - top;
  }, [current]);
  return (
    <div className="relative flex min-h-0 flex-1 flex-col">
      <nav
        ref={list}
        lang={lang}
        aria-label={label}
        onScroll={measure}
        className={`min-h-0 flex-1 scroll-py-8 px-2 ${SCROLL_AREA}`}
      >
        {children}
      </nav>
      {more.above ? <div aria-hidden="true" className={`${FADE} top-0 bg-gradient-to-b`} /> : null}
      {more.below ? (
        <div
          aria-hidden="true"
          data-more-below
          className={`${FADE} bottom-0 flex items-end justify-center bg-gradient-to-t`}
        >
          <svg
            className="h-4 w-4 text-accent"
            viewBox="0 0 16 16"
            fill="none"
            stroke="currentColor"
            strokeWidth={1.2}
            strokeLinecap="round"
            strokeLinejoin="round"
          >
            <path d="m4 6 4 4 4-4" />
          </svg>
        </div>
      ) : null}
    </div>
  );
}

/** What `AgentsSidebar` gives the navigation it draws in place of the task list. */
export interface SectionSidebarProps {
  collapsed: boolean;
  headerAction?: ReactNode;
  pane: ResizablePane;
  /** The task, or the page, the way back leads to. */
  backHref: string;
}

/**
 * The way back to the tasks, the pages in their groups, and the account menu at the foot. `current`
 * names the page shown, by whatever key; its row's bar slides as it changes.
 */
export function SectionSidebar({
  headerAction,
  pane,
  backHref,
  label,
  navLabel = label,
  navLang,
  resizeLabel,
  current,
  foot,
  children,
}: Omit<SectionSidebarProps, 'collapsed'> & {
  label: string;
  /** The list's own name, where it differs, in the language `navLang` names. */
  navLabel?: string;
  navLang?: string;
  resizeLabel: string;
  current: string | null;
  /** A page kept under the list, which does not scroll with it. */
  foot?: ReactNode;
  /** `SectionGroup`s. */
  children: ReactNode;
}) {
  const t = useT();
  const sidebar = useRef<HTMLElement>(null);
  return (
    <>
      <aside
        ref={sidebar}
        id="agents-sidebar"
        aria-label={label}
        style={{ width: pane.width }}
        className="flex min-h-0 shrink-0 flex-col bg-surface-muted pb-safe-b"
      >
        <ActiveRowSlide on={current} list={sidebar} />
        <SidebarBrand action={headerAction} />
        <div className={`px-2 pb-px ${headerAction ? '' : 'pt-2'}`}>
          <Link
            href={backHref}
            className="ui-focus-ring flex min-h-9 items-center gap-2.5 rounded-md px-2 text-[13.5px] leading-5 text-secondary transition-colors hover:bg-surface-hover hover:text-foreground phone:text-[16px] [@media(pointer:coarse)]:min-h-11"
          >
            <BackIcon />
            <span className="truncate">{t('settings.backToChats')}</span>
          </Link>
        </div>
        <PageList label={navLabel} lang={navLang} current={current}>
          {children}
        </PageList>
        {foot ? <div className="shrink-0 px-2 py-2">{foot}</div> : null}
        <div className="shrink-0 px-2 pb-2">
          <div aria-hidden="true" className="mx-2 mb-2 h-px bg-border" />
          <AccountMenu variant="sidebar" />
        </div>
      </aside>
      <PaneResizer pane={pane} label={resizeLabel} controls="agents-sidebar" />
    </>
  );
}

/** Pages of one kind, under the kind's name if it has one. */
export function SectionGroup({ label, children }: { label?: string; children: ReactNode }) {
  const labelId = useId();
  return (
    <div
      role={label ? 'group' : undefined}
      aria-labelledby={label ? labelId : undefined}
      className="mt-2 lower:mt-1.5"
    >
      {label ? (
        <p
          id={labelId}
          className={`flex min-h-7 items-center px-2 lower:min-h-6 ${SIDEBAR_SECTION_LABEL}`}
        >
          {label}
        </p>
      ) : null}
      <div className="space-y-px">{children}</div>
    </div>
  );
}

/** A page's row. The current one is a raised card, and holds the task list's crimson bar. */
export function SectionRow({
  href,
  current,
  children,
}: {
  href: string;
  current: boolean;
  children: ReactNode;
}) {
  return (
    <SectionLink
      href={href}
      aria-current={current ? 'page' : undefined}
      className={`ui-focus-ring flex min-h-9 items-center gap-2.5 rounded-md px-2 py-1 text-[13.5px] leading-5 transition-colors low:min-h-8 lower:min-h-7 phone:text-[16px] [@media(pointer:coarse)]:min-h-11 ${
        current
          ? 'relative bg-surface-raised font-medium text-foreground shadow-xs ring-1 ring-inset ring-border'
          : 'text-secondary hover:bg-surface-hover hover:text-foreground'
      }`}
    >
      {current ? <ActiveRowBar /> : null}
      {children}
    </SectionLink>
  );
}
