'use client';

import Link from 'next/link';
import dynamic from 'next/dynamic';
import NotFound from '@/app/not-found';
import { WaitlistPanel } from '@/components/features/auth/WaitlistPanel';

import { usePathname, useSearchParams } from 'next/navigation';
import { useCallback, useEffect, useRef, useState, type ReactNode } from 'react';
import { ProtectedRoute } from '@/components/features/auth/ProtectedRoute';
import { SessionSwitchWatcher } from '@/components/features/auth/SessionSwitchWatcher';
import { AgentsSidebar } from '@/components/features/agents/sidebar/AgentsSidebar';
import { SidebarFold } from '@/components/features/agents/sidebar/sidebarFold';
import { useSidebarFoldPreference } from '@/components/features/agents/sidebar/sidebarFoldPreference';
import { useAgentChangeStream } from '@/components/features/agents/agentPush';
import { AgentNotifications } from '@/components/features/agents/AgentNotifications';
import { NewVersionNotice } from '@/components/features/agents/NewVersionNotice';
import { ReconnectingNotice } from '@/components/features/agents/ReconnectingNotice';
import { FirstRunProvider } from '@/components/features/agents/firstRun';
import { AgentReadProvider } from '@/components/features/agents/AgentReadProvider';
import { isUnknownTaskAddress } from '@/components/features/agents/taskAddress';
import { useAuth, useT } from '@/components/providers';
import { hasAgentPermission } from '@/components/providers/AuthProvider';
import { useSiteConfig } from '@/components/providers/SiteConfigProvider';
import { AboutProvider } from '@/components/AboutDialog';
import { BrandMark } from '@/components/BrandMark';
import { AccountMenu } from '@/components/features/agents/sidebar/AccountMenu';
import { SIDEBAR_ICON_BUTTON } from '@/components/features/agents/sidebar/sidebarIconButton';
import {
  useApplePlatform,
  useKeyboardShortcuts,
} from '@/components/features/settings/keyboardShortcutPreferences';
import {
  isChatPath,
  isSettingsPath,
  SETTINGS_PATHS,
} from '@/components/features/settings/navigation';
import {
  matchesShortcut,
  shortcutAriaLabel,
  shortcutKeys,
  type ShortcutBinding,
} from '@/lib/keyboardShortcuts';
import { quietPointerFocus } from '@/lib/pointerFocus';
import { Tooltip } from '@/components/ui/Tooltip';

import { AdminSessionOutage } from './admin/AdminSessionOutage';
import { usePageEntrance } from './pageEntrance';
import { useSidebarMotion, type Direction } from './sidebarMotion';
import { SIDEBAR_COLLAPSED_STORAGE_KEY } from './sidebarStorage';

// The signed-out home page, loaded only for a visitor who will see it. It is
// rendered on the server too: a request without a session cookie gets the page
// in its HTML, and the browser hydrates it once this chunk is in, rather than
// painting nothing until then (#1678). Its product demo stays in the browser
// (`LandingDemo`). The loader is written out in the call, not shared with
// `loadLandingPage`, so that Next can name the chunk the server render used and
// preload it with the page.
const loadLandingPage = () =>
  import('@/components/features/landing/LandingPage').then((module) => module.LandingPage);
const LandingPage = dynamic(() =>
  import('@/components/features/landing/LandingPage').then((module) => module.LandingPage),
);

// The sections sit in one segmented track; the current one is the raised tab.
const NAV_ITEM =
  'ui-focus-ring inline-flex min-h-7 shrink-0 items-center rounded-md px-2 py-1 text-muted transition-colors hover:bg-surface-hover/70 hover:text-foreground sm:px-2.5 [@media(pointer:coarse)]:min-h-11';
const NAV_ITEM_CURRENT =
  'ui-focus-ring inline-flex min-h-7 shrink-0 items-center rounded-md bg-surface-raised px-2 py-1 text-foreground shadow-xs ring-1 ring-border/80 transition-colors sm:px-2.5 [@media(pointer:coarse)]:min-h-11';

/**
 * What a visitor without a session sees instead of being sent to sign in: the
 * home page at the root, and "page not found" at an address no task can have,
 * so a mistyped link does not ask for a sign-in that leads nowhere (#1677).
 * Every other address is a task or a page that needs one.
 */
function signedOutView(pathname: string): ReactNode {
  if (pathname === '/') return <LandingPage />;
  return isUnknownTaskAddress(pathname) ? <NotFound /> : undefined;
}

/**
 * The place of a header control that shows only while the task list is
 * closed: the control's width while it shows, none otherwise. While the list
 * opens or closes, the place grows or shrinks with it, at its pace, so the
 * name and the navigation beside it glide with the list rather than jump.
 */
function headerSlot(shown: boolean, moving: Direction | null, hiddenMargin = ''): string {
  const width = shown ? 'w-8 [@media(pointer:coarse)]:w-11' : `w-0 ${hiddenMargin}`;
  const pace = moving === 'open' ? 'duration-enter' : 'duration-exit';
  const motion = moving ? `overflow-hidden transition-[width,margin] ${pace}` : '';
  return `flex shrink-0 items-center ${width} ${motion}`;
}

/** The parts of the app the header's switch moves between. */
type Area = 'tasks' | 'admin' | 'settings';

/**
 * The area a route is in. Every route is in exactly one, so the switch always
 * lights one item: a job page is in Tasks, every `/admin` page in Admin, and
 * My settings, which the account menu opens, is an area of its own.
 */
function areaOf(pathname: string): Area {
  if (pathname === '/admin' || pathname.startsWith('/admin/')) return 'admin';
  if (isSettingsPath(pathname)) return 'settings';
  return 'tasks';
}

/**
 * One item of the switch. `aria-current` is `page` on the page the item links
 * to and `true` elsewhere in its area: the reader is in that area, but the
 * link leads to another page of it.
 */
function AreaLink({
  href,
  current,
  pathname,
  children,
}: {
  href: string;
  current: boolean;
  pathname: string;
  children: React.ReactNode;
}) {
  return (
    <Link
      href={href}
      className={current ? NAV_ITEM_CURRENT : NAV_ITEM}
      aria-current={current ? (pathname === href ? 'page' : 'true') : undefined}
    >
      {children}
    </Link>
  );
}

// App-mode shell (same fixed-overlay pattern as the playground): slim header +
// repo/task sidebar + main pane. Deep links keep working — /agents/* are real
// routes; only the marketing chrome is replaced.
function AgentsHeader({
  sidebarToggle,
  accountMenu,
  moving,
}: {
  sidebarToggle?: React.ReactNode;
  /** The account menu, while the sidebar that normally holds it is hidden. */
  accountMenu: boolean;
  /** Which way the task list is moving, while it opens or closes. */
  moving: Direction | null;
}) {
  const pathname = usePathname() ?? '/';
  const { state } = useAuth();
  const { branding } = useSiteConfig();
  const t = useT();

  // Which nav item is lit follows the route's area, not its exact path: a job
  // page is still Tasks. Settings has an item of its own, always shown, so the
  // switch says where the reader is there too, and its items stay in place
  // from one area to the next.
  const area = areaOf(pathname);

  // When the switch scrolls (a phone, an administrator), the current item may
  // sit out of view. Bring it in by moving the switch only, never the page.
  const navRef = useRef<HTMLElement>(null);
  useEffect(() => {
    const nav = navRef.current;
    const current = nav?.querySelector<HTMLElement>('[aria-current]');
    if (!nav || !current) return;
    const box = nav.getBoundingClientRect();
    const item = current.getBoundingClientRect();
    if (item.right > box.right) nav.scrollLeft += item.right - box.right;
    else if (item.left < box.left) nav.scrollLeft -= box.left - item.left;
  }, [area, pathname]);

  // One row at every width: on a phone a second row for the nav cost the
  // conversation a touch target's height. Below `md` the nav is sized first and
  // the app name truncates into what is left, down to the toggle and the mark;
  // from `md` the name is sized first and the nav scrolls instead.
  return (
    <header className="grid shrink-0 grid-cols-[minmax(4.75rem,1fr)_minmax(0,auto)_auto] items-center gap-x-2 border-b border-border bg-surface px-3 py-1.5 sm:px-4 md:grid-cols-[minmax(0,auto)_minmax(0,1fr)_auto]">
      <div className="flex min-w-0 items-center gap-1.5 sm:gap-2">
        {/* An empty place takes back the gap after it, so the name sits where
            it always did while the list is open. */}
        <span className={headerSlot(Boolean(sidebarToggle), moving, '-mr-1.5 sm:-mr-2')}>
          {sidebarToggle}
        </span>
        <Link
          href="/"
          className="ui-focus-ring group flex min-w-0 items-center gap-2 rounded-md text-sm font-semibold tracking-tight text-foreground"
        >
          <BrandMark className="h-6 w-6 transition-transform group-hover:-rotate-6" />
          <span className="truncate">{branding.appName}</span>
        </Link>
        {branding.orgName && (
          <a
            href={branding.orgUrl}
            className="hidden border-l border-border pl-2.5 text-xs text-muted transition-colors hover:text-accent lg:inline"
            target="_blank"
            rel="noopener noreferrer"
          >
            {branding.orgName}
          </a>
        )}
      </div>
      {/* Signing out, the theme and the language stay within reach when the
          task list is hidden: the sidebar's account row goes with it. */}
      <div className={`col-start-3 row-start-1 min-h-8 ${headerSlot(accountMenu, moving)}`}>
        {accountMenu ? <AccountMenu variant="header" /> : null}
      </div>
      <nav
        ref={navRef}
        aria-label={t('nav.aria')}
        className="col-start-2 row-start-1 flex min-w-0 max-w-full items-center gap-0.5 overflow-x-auto justify-self-end rounded-lg bg-surface-muted p-0.5 text-xs font-medium ring-1 ring-inset ring-border/70"
      >
        {/* Guarded like every other external link here, and for a sharper
            reason than tidiness: an anchor with an empty `href` resolves to the
            current document, so with `target="_blank"` an unconfigured status
            URL opened a second tab showing the page you were already on. A
            deployment with no status page should have no Status link. */}
        {branding.statusUrl && (
          <a
            href={branding.statusUrl}
            className={NAV_ITEM}
            target="_blank"
            rel="noopener noreferrer"
          >
            {t('nav.status')}
          </a>
        )}
        <AreaLink href="/" current={area === 'tasks'} pathname={pathname}>
          {t('nav.agents')}
        </AreaLink>
        {/* Admin-only, matching the endpoints it
            calls — the guard on the page is the one that counts; hiding the
            link only keeps it out of the way of everyone else. */}
        {hasAgentPermission(state.user?.agent_access, 'agent.admin') && (
          <AreaLink href="/admin" current={area === 'admin'} pathname={pathname}>
            {t('nav.admin')}
          </AreaLink>
        )}
        <AreaLink href={SETTINGS_PATHS.profile} current={area === 'settings'} pathname={pathname}>
          {t('settings.title')}
        </AreaLink>
      </nav>
    </header>
  );
}

function SidebarToggleButton({
  sidebarCollapsed,
  onToggleSidebar,
  shortcut,
  settings = false,
}: {
  sidebarCollapsed: boolean;
  onToggleSidebar: () => void;
  shortcut: ShortcutBinding | null;
  settings?: boolean;
}) {
  const t = useT();
  const apple = useApplePlatform();
  const label = settings
    ? sidebarCollapsed
      ? t('settings.expandNavigation')
      : t('settings.collapseNavigation')
    : sidebarCollapsed
      ? t('nav.expandTaskList')
      : t('nav.collapseTaskList');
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
        <svg
          aria-hidden="true"
          className="h-4 w-4"
          fill="none"
          viewBox="0 0 24 24"
          stroke="currentColor"
          strokeWidth={1.8}
        >
          <rect x="3.5" y="4" width="17" height="16" rx="2" />
          <path d="M9.5 4v16" />
        </svg>
      </button>
    </Tooltip>
  );
}

/** The owner's change stream, held once per tab for every list and page in it. */
function AgentChangeStream({ userId }: { userId: string | undefined }) {
  useAgentChangeStream(userId);
  return null;
}

function AgentsShell({
  children,
  sidebarCollapsed,
  sidebarFrame,
  sidebarToggle,
  mobileSidebarOpen,
  onSidebarNavigate,
  settingsNavigation,
}: {
  children: React.ReactNode;
  sidebarCollapsed: boolean;
  /** The frame whose width moves as the list opens and closes. */
  sidebarFrame: React.RefObject<HTMLDivElement>;
  sidebarToggle?: React.ReactNode;
  mobileSidebarOpen: boolean;
  onSidebarNavigate: () => void;
  settingsNavigation?: { backHref: string };
}) {
  const { state } = useAuth();
  const workspace = usePageEntrance<HTMLElement>();

  // Current admission decides access; without it the account applies or waits.
  if (!hasAgentPermission(state.user?.agent_access, 'agent.use') && state.user) {
    return <WaitlistPanel key={state.user.id} />;
  }

  // One first-run answer for the sidebar and every page, asked for here once
  // rather than by each of them. Keyed by account, so another one starts over.
  // The phone's open task list hides the page, and any checklist on it.
  return (
    <FirstRunProvider key={state.user?.id} userId={state.user?.id} pageHidden={mobileSidebarOpen}>
      <AgentReadProvider userId={state.user?.id}>
        <AgentChangeStream userId={state.user?.id} />
        <AgentNotifications />
        <div className="flex min-h-0 flex-1">
          {/* A row or button clicked in the list shows no focus ring when a
              key is pressed later; keyboard focus still does. */}
          <div
            ref={sidebarFrame}
            {...quietPointerFocus}
            className={`flex min-h-0 shrink-0 ${mobileSidebarOpen ? 'max-md:w-full max-md:[&>aside]:!w-full max-md:[&>[role=separator]]:hidden' : ''}`}
            onClick={(event) => {
              if (mobileSidebarOpen && (event.target as HTMLElement).closest('a[href]'))
                onSidebarNavigate();
            }}
          >
            <AgentsSidebar
              collapsed={sidebarCollapsed}
              headerAction={sidebarToggle}
              settingsNavigation={settingsNavigation}
            />
          </div>
          <main
            ref={workspace}
            id="agents-workspace"
            hidden={mobileSidebarOpen}
            tabIndex={-1}
            className="min-w-0 flex-1 overflow-y-auto bg-surface outline-none"
          >
            {children}
          </main>
        </div>
      </AgentReadProvider>
    </FirstRunProvider>
  );
}

export default function AgentsLayout({ children }: { children: React.ReactNode }) {
  const { state } = useAuth();
  const [shortcuts] = useKeyboardShortcuts(state.user?.id);
  const pathname = usePathname();
  const search = useSearchParams().toString();
  const onSettings = isSettingsPath(pathname ?? '');
  const t = useT();
  const [chatReturn, setChatReturn] = useState<{ userId?: string; href: string }>({ href: '/' });
  useEffect(() => {
    const userId = state.user?.id;
    const key = userId ? `agents.settings.return:${encodeURIComponent(userId)}` : null;
    let href = '/';
    try {
      if (pathname && isChatPath(pathname)) {
        href = pathname + window.location.search + window.location.hash;
        if (key) window.sessionStorage.setItem(key, href);
      } else if (key) {
        const stored = window.sessionStorage.getItem(key);
        if (stored && isChatPath(stored.split(/[?#]/)[0])) href = stored;
      }
    } catch {
      // Settings still works without browser storage.
      if (pathname && isChatPath(pathname)) href = pathname;
      else {
        setChatReturn((previous) =>
          previous.userId === userId ? previous : { userId, href: '/' },
        );
        return;
      }
    }
    setChatReturn({ userId, href });
  }, [pathname, search, state.user?.id]);
  const [sidebarCollapsed, setSidebarCollapsed] = useState(false);
  const [mobile, setMobile] = useState(false);
  const [mobileSidebarOpen, setMobileSidebarOpen] = useState(false);
  // One remembered choice for every area, Admin included, so the list's toggle
  // and the account menu stay where they are as the reader moves between
  // Tasks, Admin and Settings. Folding the list on Admin folds it everywhere.
  const collapsed = mobile ? !mobileSidebarOpen : sidebarCollapsed;
  const motion = useSidebarMotion(collapsed, !mobile);
  const startMotion = motion.start;

  // With the owner's setting on, a run's sandbox starting folds the task list
  // away, once for each start, so the run has the page's width. Off, the list
  // stays as the reader left it. Not from under a reader using the list, and
  // never as the choice the task app remembers: that stays the reader's.
  const [foldOnStart] = useSidebarFoldPreference(state.user?.id);
  const foldedStarts = useRef(new Set<string>());
  const foldForSandbox = useCallback(
    (start: string) => {
      if (!foldOnStart || foldedStarts.current.has(start)) return;
      foldedStarts.current.add(start);
      const sidebar = document.getElementById('agents-sidebar');
      if (!sidebar || sidebar.contains(document.activeElement)) return;
      startMotion('close');
      setSidebarCollapsed(true);
    },
    [foldOnStart, startMotion],
  );

  const closeMobileSidebar = useCallback(() => {
    setMobileSidebarOpen(false);
    window.requestAnimationFrame(() => document.getElementById('agents-workspace')?.focus());
  }, []);

  const toggleSidebar = useCallback(() => {
    // A portaled modal stays visible when the workspace is hidden. Keep its
    // focus cycle intact instead of moving focus to the task list behind it.
    if (
      [...document.querySelectorAll('[aria-modal="true"], dialog[open]')].some(
        (dialog) => !dialog.closest('[hidden], [aria-hidden="true"]'),
      )
    ) {
      return;
    }
    if (mobile) {
      if (mobileSidebarOpen) {
        closeMobileSidebar();
        return;
      }
      setMobileSidebarOpen((current) => !current);
      return;
    }
    startMotion(collapsed ? 'open' : 'close');
    setSidebarCollapsed((current) => {
      const next = !current;
      try {
        window.localStorage.setItem(SIDEBAR_COLLAPSED_STORAGE_KEY, next ? '1' : '0');
      } catch {
        // Non-persisted collapse still works for this session.
      }
      return next;
    });
  }, [mobile, mobileSidebarOpen, closeMobileSidebar, collapsed, startMotion]);

  useEffect(() => {
    if (typeof window.matchMedia !== 'function') return;
    const query = window.matchMedia('(max-width: 767px)');
    const sync = () => {
      const hadSidebarFocus = document
        .getElementById('agents-sidebar')
        ?.contains(document.activeElement);
      setMobile(query.matches);
      setMobileSidebarOpen(false);
      if (hadSidebarFocus)
        window.requestAnimationFrame(() => document.getElementById('agents-workspace')?.focus());
    };
    sync();
    query.addEventListener('change', sync);
    return () => query.removeEventListener('change', sync);
  }, []);

  useEffect(() => {
    if (pathname === '/') void loadLandingPage().catch(() => undefined);
  }, [pathname]);

  useEffect(() => setMobileSidebarOpen(false), [pathname]);

  useEffect(() => {
    if (!mobileSidebarOpen) return;
    document
      .getElementById('agents-sidebar')
      ?.querySelector<HTMLElement>('a[href], button:not([disabled]), input:not([disabled])')
      ?.focus();
    const closeOnEscape = (event: KeyboardEvent) => {
      if (event.key !== 'Escape' || event.defaultPrevented) return;
      setMobileSidebarOpen(false);
      document.getElementById('agents-sidebar-toggle')?.focus();
    };
    window.addEventListener('keydown', closeOnEscape);
    return () => window.removeEventListener('keydown', closeOnEscape);
  }, [mobileSidebarOpen]);

  // Read after mount so the server-rendered shell and the first client render
  // agree; the sidebar then folds away on the same frame as hydration.
  useEffect(() => {
    try {
      // A page's effects run first: a sandbox that started as it opened has
      // already folded the list, and the remembered choice leaves it folded.
      const stored = window.localStorage.getItem(SIDEBAR_COLLAPSED_STORAGE_KEY) === '1';
      setSidebarCollapsed((folded) => folded || stored);
    } catch {
      // Blocked storage just means the sidebar starts open.
    }
  }, []);

  useEffect(() => {
    const handleKeyDown = (event: KeyboardEvent) => {
      if (!matchesShortcut(event, shortcuts.sidebar)) return;

      event.preventDefault();
      if (!event.repeat) {
        toggleSidebar();
      }
    };

    window.addEventListener('keydown', handleKeyDown);
    return () => window.removeEventListener('keydown', handleKeyDown);
  }, [toggleSidebar, shortcuts.sidebar]);

  return (
    <SessionSwitchWatcher>
      {/* An admin page that cannot read the session keeps the admin sections
          and tries again by itself. */}
      <ProtectedRoute
        signedOut={signedOutView(pathname ?? '')}
        unavailable={areaOf(pathname ?? '') === 'admin' ? <AdminSessionOutage /> : undefined}
      >
        {/* About is held here, not in the account menu that opens it: that
            menu unmounts with the task list, and the list's link handler
            would close the phone's drawer on a link tapped in About. */}
        <AboutProvider>
          <div className="fixed inset-0 z-50 flex flex-col bg-surface-muted">
            {/* `not-sr-only`, which shows the link on focus, also sets its
                padding to 0, so the padding comes with the focus too. */}
            <a
              href="#agents-workspace"
              onClick={closeMobileSidebar}
              className="ui-focus-ring sr-only z-[60] rounded-lg bg-surface font-medium text-foreground shadow-card focus:not-sr-only focus:absolute focus:left-3 focus:top-3 focus:px-4 focus:py-3"
            >
              {t('nav.skipToWorkspace')}
            </a>
            <AgentsHeader
              moving={motion.direction}
              accountMenu={!hasAgentPermission(state.user?.agent_access, 'agent.use') || collapsed}
              sidebarToggle={
                mobile || collapsed ? (
                  <SidebarToggleButton
                    shortcut={shortcuts.sidebar}
                    settings={onSettings}
                    sidebarCollapsed={collapsed}
                    onToggleSidebar={toggleSidebar}
                  />
                ) : undefined
              }
            />
            <ReconnectingNotice />
            <NewVersionNotice />
            <AgentsShell
              settingsNavigation={
                onSettings
                  ? { backHref: chatReturn.userId === state.user?.id ? chatReturn.href : '/' }
                  : undefined
              }
              sidebarCollapsed={collapsed && !motion.closing}
              sidebarFrame={motion.frameRef}
              sidebarToggle={
                !mobile && !collapsed ? (
                  <SidebarToggleButton
                    shortcut={shortcuts.sidebar}
                    settings={onSettings}
                    sidebarCollapsed={false}
                    onToggleSidebar={toggleSidebar}
                  />
                ) : undefined
              }
              mobileSidebarOpen={mobileSidebarOpen}
              onSidebarNavigate={closeMobileSidebar}
            >
              <SidebarFold.Provider value={foldForSandbox}>{children}</SidebarFold.Provider>
            </AgentsShell>
            {/* No footer here. A strip of credits and build details under every
              page took its height from the conversation on short windows and
              phones; About in the account menu shows them instead. */}
          </div>
        </AboutProvider>
      </ProtectedRoute>
    </SessionSwitchWatcher>
  );
}
