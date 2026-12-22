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
import { isChatPath, isSettingsPath } from '@/components/features/settings/navigation';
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
import { useHeaderMotion, useSidebarMotion } from './sidebarMotion';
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

/** The parts of the app a signed-in reader moves between. */
type Area = 'tasks' | 'admin' | 'settings';

/**
 * The area a route is in. Every route is in exactly one: a job page is in
 * Tasks, every `/admin` page in Admin, and My settings is an area of its own.
 * The account menu lists Admin and My settings and marks the current one; the
 * app's name and "New task" lead back to Tasks.
 */
function areaOf(pathname: string): Area {
  if (pathname === '/admin' || pathname.startsWith('/admin/')) return 'admin';
  if (isSettingsPath(pathname)) return 'settings';
  return 'tasks';
}

/**
 * Where the slim header is in the task list's motion: `entering` while the
 * list closes and the header takes its height, `leaving` while the list opens
 * and the header gives it back, `steady` otherwise.
 */
type HeaderPhase = 'steady' | 'entering' | 'leaving';

/** Which of the header and the list's top row show, and how. */
interface ShellChrome {
  /** The account has a task list at all. */
  hasList: boolean;
  /** The list is closed, or drawn only until it has finished opening. */
  listClosed: boolean;
  /** The slim header is drawn. */
  header: boolean;
  headerPhase: HeaderPhase;
  /** The header holds the account menu: no list row holds it. */
  headerAccount: boolean;
  /** The list has its own top row, with the app's name and the toggle. */
  listTopRow: boolean;
}

/**
 * Beside an open list there is no header: the list's top row holds the name
 * and the toggle. As the list closes the header takes its height in step, and
 * as the list opens it gives the height back, so the page under it glides
 * instead of jumping by a row; the list keeps its top row until it is gone.
 * A phone's list is a drawer under the header, which is always there.
 */
function shellChrome({
  mobile,
  collapsed,
  hasList,
  closing,
  moving,
}: {
  mobile: boolean;
  collapsed: boolean;
  hasList: boolean;
  /** The list is closed but still shrinking. */
  closing: boolean;
  /** The list is opening or closing. */
  moving: boolean;
}): ShellChrome {
  const opening = moving && !collapsed;
  const listClosed = collapsed || opening;
  return {
    hasList,
    listClosed,
    header: mobile || listClosed || !hasList,
    headerPhase: closing ? 'entering' : opening ? 'leaving' : 'steady',
    headerAccount: !hasList || listClosed,
    listTopRow: !mobile && (!collapsed || closing),
  };
}

/**
 * The slim header: the list's toggle, the app's name and the account menu. It
 * shows only where the task list cannot hold them: while the list is closed,
 * at a phone's width (the list is a drawer there, under this header), and for
 * an account that has no list. While the list is open beside the page its own
 * top row holds the name and the toggle, and its last row the account, so the
 * page keeps the window's full height.
 */
function AgentsHeader({ chrome, toggle }: { chrome: ShellChrome; toggle: ToggleProps }) {
  const { branding } = useSiteConfig();
  const ref = useHeaderMotion(chrome.headerPhase);
  // A leaving header is a picture of the one that was there: the open list
  // already holds the live toggle and account row. `useHeaderMotion` makes it
  // inert as well.
  const leaving = chrome.headerPhase === 'leaving';
  return (
    <header
      ref={ref}
      aria-hidden={leaving ? 'true' : undefined}
      className="flex h-[52px] shrink-0 items-center gap-1 bg-surface pl-2 pr-4"
    >
      {chrome.hasList ? (
        <SidebarToggleButton {...toggle} sidebarCollapsed={chrome.listClosed} ghost={leaving} />
      ) : null}
      <Link
        href="/"
        // The mark sits 8px after the toggle, or on the 16px edge without one.
        className={`ui-focus-ring group flex min-w-0 items-center gap-[9px] rounded-md text-sm font-semibold tracking-[-0.01em] text-foreground ${chrome.hasList ? 'ml-1' : 'ml-2'}`}
      >
        <BrandMark className="h-[22px] w-[22px] transition-transform group-hover:-rotate-6" />
        <span className="truncate">{branding.appName}</span>
      </Link>
      {/* Signing out, the theme and the language stay within reach when the
          task list is hidden: the sidebar's account row goes with it. */}
      {chrome.headerAccount ? (
        <span className="ml-auto flex shrink-0 items-center pl-2">
          <AccountMenu variant="header" />
        </span>
      ) : null}
    </header>
  );
}

/** What every drawing of the list's toggle shares. */
type ToggleProps = {
  shortcut: ShortcutBinding | null;
  settings: boolean;
  onToggleSidebar: () => void;
};

function SidebarToggleButton({
  sidebarCollapsed,
  onToggleSidebar,
  shortcut,
  settings = false,
  ghost = false,
}: {
  sidebarCollapsed: boolean;
  onToggleSidebar: () => void;
  shortcut: ShortcutBinding | null;
  settings?: boolean;
  /**
   * The toggle of a list or header that is on its way out. It is drawn so that
   * nothing jumps, and is neither named nor reachable: the live toggle is
   * already in the other place.
   */
  ghost?: boolean;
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
  const icon = (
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
  if (ghost) {
    return (
      <span aria-hidden="true" className={SIDEBAR_ICON_BUTTON}>
        {icon}
      </span>
    );
  }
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
        {icon}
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
  header,
  mobileSidebarOpen,
  onSidebarNavigate,
  settingsNavigation,
}: {
  children: React.ReactNode;
  sidebarCollapsed: boolean;
  /** The frame whose width moves as the list opens and closes. */
  sidebarFrame: React.RefObject<HTMLDivElement>;
  sidebarToggle?: React.ReactNode;
  /**
   * The slim header, where it belongs over the page only: beside the list, so
   * a list that is closing or opening is not pushed down by it.
   */
  header?: React.ReactNode;
  mobileSidebarOpen: boolean;
  onSidebarNavigate: () => void;
  settingsNavigation?: { backHref: string };
}) {
  const { state } = useAuth();
  const workspace = usePageEntrance<HTMLElement>();

  // Current admission decides access; without it the account applies or waits.
  if (!hasAgentPermission(state.user?.agent_access, 'agent.use') && state.user) {
    return (
      <>
        {header}
        <WaitlistPanel key={state.user.id} />
      </>
    );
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
          <div className="flex min-h-0 min-w-0 flex-1 flex-col">
            {header}
            <main
              ref={workspace}
              id="agents-workspace"
              hidden={mobileSidebarOpen}
              tabIndex={-1}
              className="min-h-0 min-w-0 flex-1 overflow-y-auto bg-surface outline-none"
            >
              {children}
            </main>
          </div>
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
  const chrome = shellChrome({
    mobile,
    collapsed,
    hasList: hasAgentPermission(state.user?.agent_access, 'agent.use'),
    closing: motion.closing,
    moving: motion.moving,
  });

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
    // The toggle is drawn anew where it goes, in the list or in the header.
    // A reader who pressed it from the keyboard stays on it.
    if (document.activeElement?.id === 'agents-sidebar-toggle') {
      window.requestAnimationFrame(() => document.getElementById('agents-sidebar-toggle')?.focus());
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

  const toggle = {
    shortcut: shortcuts.sidebar,
    settings: onSettings,
    onToggleSidebar: toggleSidebar,
  };
  const header = chrome.header ? <AgentsHeader chrome={chrome} toggle={toggle} /> : null;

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
            {/* A phone's header spans the window, over the drawer. Elsewhere
                the header is the page's own, beside the list (`AgentsShell`). */}
            {mobile ? header : null}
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
              header={mobile ? undefined : header}
              sidebarToggle={
                // Passed only where the list has a top row of its own, which a
                // closing list keeps until it is gone.
                chrome.listTopRow ? (
                  <SidebarToggleButton {...toggle} sidebarCollapsed={false} ghost={collapsed} />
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
