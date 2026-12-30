'use client';

import Link from 'next/link';
import type { ReactNode, Ref } from 'react';
import { BrandMark } from '@/components/BrandMark';
import { SIDEBAR_ICON_BUTTON } from '@/components/features/agents/sidebar/sidebarIconButton';
import { useTasksForYou } from '@/components/features/agents/sidebar/forYou';
import { useApplePlatform } from '@/lib/keyboardShortcutPreferences';
import { useT } from '@/components/providers';
import { useSiteConfig } from '@/components/providers/SiteConfigProvider';
import { BackIcon } from '@/components/ui/icons';
import { Tooltip } from '@/components/ui/Tooltip';
import { isSettingsPath, USAGE_PATH } from '@/lib/appPaths';
import type { TranslationKey } from '@/lib/i18n/translate';
import { shortcutAriaLabel, shortcutKeys, type ShortcutBinding } from '@/lib/keyboardShortcuts';

// The parts around the page that the shell (`layout.tsx`) and the frame it opens with
// (`OpeningShell.tsx`) both draw.

/**
 * The app's frame: the whole window, or what a touch keyboard leaves of it. Its ground is drawn to
 * the top and left edges of the screen; the page and the task list reach the others themselves, and
 * on a phone, where one lies over the other, all of them.
 */
export const SHELL_FRAME =
  'fixed inset-x-0 bottom-view-b top-view-t z-50 flex flex-col bg-surface-muted pl-safe-l pt-safe-t compact:bg-surface compact:pl-0 compact:pt-0';
/** What a phone's page keeps clear in the frame's place. */
export const PAGE_EDGES = 'compact:pl-safe-l compact:pt-safe-t';

/** The page and its bar. Settings and Usage are cards on a phone (`design/styles/settings.css`). */
export function pageClasses(path: string): string {
  const cards = isSettingsPath(path) || path === USAGE_PATH;
  return cards ? `${PAGE_EDGES} ui-cards-page` : PAGE_EDGES;
}

/** The bar over the page on a phone, and at every width for an account with no task list. */
export function ShellHeader({
  toggle,
  account,
  pageRef,
  page,
  className = '',
}: {
  /** The task list's toggle; none for an account with no list. */
  toggle: ReactNode;
  account: ReactNode;
  /** Where a page puts its own part of a phone's bar (`PhoneBar`), in place of the app's name. */
  pageRef?: Ref<HTMLDivElement>;
  /** That part as the opening frame draws it. */
  page?: ReactNode;
  className?: string;
}) {
  const { branding } = useSiteConfig();
  return (
    <header
      className={`app-bar flex h-[52px] shrink-0 items-center gap-1 bg-surface pl-2 pr-[max(1rem,var(--ui-safe-right))] ${className}`}
    >
      {toggle}
      <div ref={pageRef} data-page-bar="" className="hidden min-w-0 flex-1 items-center">
        {page}
      </div>
      <Link
        href="/"
        className={`app-bar-own ui-focus-ring group flex min-w-0 items-center gap-[9px] rounded-md text-sm font-semibold tracking-[-0.01em] text-foreground ${toggle ? 'ml-1' : 'ml-2'}`}
      >
        <BrandMark className="h-[22px] w-[22px] transition-transform group-hover:-rotate-6" />
        <span className="truncate">{branding.appName}</span>
      </Link>
      {account ? (
        <span className="app-bar-own ml-auto flex shrink-0 items-center pl-2">{account}</span>
      ) : null}
    </header>
  );
}

export type ToggleProps = {
  shortcut: ShortcutBinding | null;
  settings: boolean;
  admin: boolean;
  onToggleSidebar: () => void;
};

function toggleLabel(
  { settings, admin }: Pick<ToggleProps, 'settings' | 'admin'>,
  collapsed: boolean,
): TranslationKey {
  if (settings) return collapsed ? 'settings.expandNavigation' : 'settings.collapseNavigation';
  if (admin) return collapsed ? 'nav.expandAdminSections' : 'nav.collapseAdminSections';
  return collapsed ? 'nav.expandTaskList' : 'nav.collapseTaskList';
}

/** What is left of the page beside a phone's open list: a way back to it. */
export function PageStrip({
  settings,
  admin,
  onToggleSidebar,
  className,
}: ToggleProps & { className: string }) {
  const t = useT();
  return (
    <button
      type="button"
      onClick={onToggleSidebar}
      aria-label={t(toggleLabel({ settings, admin }, false))}
      aria-expanded
      aria-controls="agents-sidebar"
      className={className}
    />
  );
}

/** The toggle's place, drawn but neither named nor reachable. */
export function SidebarToggleGhost({
  phone = false,
  settings = false,
}: {
  phone?: boolean;
  settings?: boolean;
}) {
  return (
    <span
      aria-hidden="true"
      className={`${SIDEBAR_ICON_BUTTON} ${phone ? '!text-foreground' : ''}`}
    >
      {phone ? <PhoneListIcon back={settings} /> : <SidebarIcon />}
    </span>
  );
}

/** The same button in a phone's bar, over the list it opens. */
export function PhoneListButton({ shortcut, settings, admin, onToggleSidebar }: ToggleProps) {
  const t = useT();
  const apple = useApplePlatform();
  const { count, waits } = useTasksForYou();
  // On settings and admin pages it opens their sections.
  const said = settings || admin ? 0 : count;
  const label = t(toggleLabel({ settings, admin }, true));
  return (
    <Tooltip content={label} shortcut={shortcut ? shortcutKeys(shortcut, apple) : undefined}>
      <button
        id="agents-sidebar-toggle"
        type="button"
        onClick={onToggleSidebar}
        aria-label={said ? t('nav.expandTaskListForYou', { count: said }) : label}
        aria-expanded={false}
        aria-controls="agents-sidebar"
        aria-keyshortcuts={shortcutAriaLabel(shortcut, apple)}
        className={`relative ${SIDEBAR_ICON_BUTTON} !text-foreground`}
      >
        <PhoneListIcon back={settings} short={said > 0} />
        {said ? (
          <span
            // Another number, or another ink, arrives as a new one.
            key={`${said}:${waits}`}
            className={`ui-icon-in absolute left-[calc(50%+3px)] top-1 min-w-4 rounded-full px-0.5 text-center text-[12px] font-semibold leading-4 tabular-nums text-surface ${waits ? 'bg-status-warning' : 'bg-secondary'}`}
          >
            {said}
          </span>
        ) : null}
      </button>
    </Tooltip>
  );
}

/**
 * Three lines, the upper two shorter where a number stands over their ends. On a phone's settings
 * page, whose sections are what one comes back to, an arrow. A wider window has the app's name
 * beside it, and there an arrow would lead away from the settings.
 */
function PhoneListIcon({ back, short = false }: { back: boolean; short?: boolean }) {
  return (
    <>
      {back ? (
        <span className="hidden phone:block">
          <BackIcon size={20} />
        </span>
      ) : null}
      <svg
        aria-hidden="true"
        className={`h-[22px] w-[22px] ${back ? 'phone:hidden' : ''}`}
        fill="none"
        viewBox="0 0 24 24"
        stroke="currentColor"
        strokeWidth={1.7}
        strokeLinecap="round"
      >
        <path d={short ? 'M4 7h7M4 12h10M4 17h10' : 'M4 7h16M4 12h16M4 17h10'} />
      </svg>
    </>
  );
}

function SidebarIcon() {
  return (
    <svg
      aria-hidden="true"
      className="h-4 w-4"
      fill="none"
      viewBox="0 0 16 16"
      stroke="currentColor"
      strokeWidth={1.3}
    >
      <rect x="2" y="3" width="12" height="10" rx="2.5" />
      <path d="M6 3v10" />
    </svg>
  );
}

export function SidebarToggleButton({
  sidebarCollapsed,
  onToggleSidebar,
  shortcut,
  settings,
  admin,
}: ToggleProps & { sidebarCollapsed: boolean }) {
  const t = useT();
  const apple = useApplePlatform();
  const label = t(toggleLabel({ settings, admin }, sidebarCollapsed));
  return (
    <Tooltip content={label} shortcut={shortcut ? shortcutKeys(shortcut, apple) : undefined}>
      <button
        id="agents-sidebar-toggle"
        type="button"
        onClick={onToggleSidebar}
        aria-label={label}
        aria-expanded={!sidebarCollapsed}
        aria-controls="agents-sidebar"
        aria-keyshortcuts={shortcutAriaLabel(shortcut, apple)}
        className={SIDEBAR_ICON_BUTTON}
      >
        <SidebarIcon />
      </button>
    </Tooltip>
  );
}
