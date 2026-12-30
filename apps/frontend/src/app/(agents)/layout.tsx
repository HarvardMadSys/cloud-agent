'use client';

import '@/lib/i18n/dictionaries/agents';
import Link from 'next/link';
import dynamic from 'next/dynamic';
import { DeferredAdminSidebar } from '@/components/features/admin/DeferredAdminSidebar';
import { DeferredWaitlistPanel } from '@/components/features/auth/DeferredWaitlistPanel';

import { usePathname, useSearchParams } from 'next/navigation';
import { useCallback, useEffect, useRef, useState, type ReactNode, type RefObject } from 'react';
import { PageNotFound } from '@/components/PageNotFound';
import { ProtectedRoute } from '@/components/features/auth/ProtectedRoute';
import { SessionSwitchWatcher } from '@/components/features/auth/SessionSwitchWatcher';
import { AgentsSidebar } from '@/components/features/agents/sidebar/AgentsSidebar';
import { SidebarFold } from '@/components/features/agents/sidebar/sidebarFold';
import { SidebarMotionSignal } from '@/components/features/agents/sidebar/sidebarMotionSignal';
import { useSidebarFoldPreference } from '@/lib/sidebarFoldPreference';
import { useAgentChangeStream } from '@/components/features/agents/agentPush';
import { DeferredAgentNotifications } from '@/components/features/agents/DeferredAgentNotifications';
import { DeferredNewVersionNotice } from '@/components/features/agents/DeferredNewVersionNotice';
import { ReconnectingNotice } from '@/components/features/agents/ReconnectingNotice';
import { FirstRunProvider } from '@/components/features/agents/composer/firstRun';
import { OpeningContext, useOpening, type Opening } from '@/components/features/agents/opening';
import { PhoneBarPlace } from '@/components/ui/phoneBar';
import { AgentReadProvider } from '@/components/features/agents/AgentReadProvider';
import { returnToPage, useSectionPath } from '@/components/features/agents/sectionOpening';
import { isUnknownTaskAddress } from '@/components/features/agents/taskAddress';
import { useAuth, useT } from '@/components/providers';
import { hasAgentPermission } from '@/components/providers/AuthProvider';
import { showsAdminSections, sidebarNavigation } from './sidebarNavigation';
import { AboutProvider } from '@/components/AboutDialog';
import { AccountMenu } from '@/components/features/agents/sidebar/AccountMenu';
import { SIDEBAR_ICON_BUTTON } from '@/components/features/agents/sidebar/sidebarIconButton';
import { useKeyboardShortcuts } from '@/lib/keyboardShortcutPreferences';
import { isChatPath, isSettingsPath } from '@/lib/appPaths';
import { matchesShortcut } from '@/lib/keyboardShortcuts';
import { useLoadWhen } from '@/lib/onDemand';
import { quietPointerFocus } from '@/lib/pointerFocus';
import { useBackCloses } from '@/lib/backCloses';
import { COMPACT_QUERY } from '@/lib/phoneQuery';
import { useEscape } from '@/components/ui/escapeLayers';
import { Tooltip } from '@/components/ui/Tooltip';
import { PencilIcon } from '@/components/ui/icons';

import { DeferredAdminOutline } from './admin/DeferredAdminOutline';
import { DeferredAdminSessionOutage } from './admin/DeferredAdminSessionOutage';
import { OpeningShell } from './OpeningShell';
import { asideClasses, usePageAside } from './pageAside';
import { usePageEntrance } from './pageEntrance';
import { SectionStage } from './SectionStage';
import {
  PAGE_EDGES,
  pageClasses,
  PageStrip,
  PhoneListButton,
  SHELL_FRAME,
  ShellHeader,
  SidebarToggleButton,
  SidebarToggleGhost,
  type ToggleProps,
} from './shellChrome';
import { useSidebarMotion, type Direction } from './sidebarMotion';
import { SIDEBAR_COLLAPSED_STORAGE_KEY } from '@/lib/sidebarPlace';

// Rendered on the server too, so a request without a session gets the page in its HTML. The loader
// is written out in the call so that Next can name the chunk and preload it. Nothing here asks for
// it ahead of time: a signed-in home page would download it for nothing (`preloadLandingPage`).
const LandingPage = dynamic(() =>
  import('@/components/features/landing/LandingPage').then((module) => module.LandingPage),
);

/**
 * The home page at the root, and "page not found" at an address no task can have, so a mistyped
 * link does not ask for a sign-in that leads nowhere. Every other address needs a session.
 */
function signedOutView(pathname: string): ReactNode {
  if (pathname === '/') return <LandingPage />;
  return isUnknownTaskAddress(pathname) ? <PageNotFound as="main" /> : undefined;
}

type Area = 'tasks' | 'admin' | 'settings';

function areaOf(pathname: string): Area {
  if (pathname === '/admin' || pathname.startsWith('/admin/')) return 'admin';
  if (isSettingsPath(pathname)) return 'settings';
  return 'tasks';
}

interface ShellChrome {
  hasList: boolean;
  header: boolean;
  rail: boolean;
  listTopRow: boolean;
}

/**
 * At a laptop's width there is no header: the open list's top row, kept until the list has
 * finished closing, or the rail beside the page holds the toggle. A phone's list lies under the
 * page, header and all, and an account with no list has the header alone.
 */
function shellChrome({
  mobile,
  collapsed,
  hasList,
  closing,
}: {
  mobile: boolean;
  collapsed: boolean;
  hasList: boolean;
  /** The list is closed but still shrinking. */
  closing: boolean;
}): ShellChrome {
  return {
    hasList,
    header: mobile || !hasList,
    rail: !mobile && hasList,
    listTopRow: !mobile && (!collapsed || closing),
  };
}

function AgentsHeader({
  chrome,
  toggle,
  pageRef,
}: {
  chrome: ShellChrome;
  toggle: ToggleProps;
  pageRef: (place: HTMLDivElement | null) => void;
}) {
  return (
    <ShellHeader
      pageRef={pageRef}
      // Out of reach while the list is open: `PageStrip` is the way back then.
      toggle={chrome.hasList ? <PhoneListButton {...toggle} /> : null}
      account={<AccountMenu variant="header" />}
    />
  );
}

/** The rail's place grows or shrinks at the list's pace, so the page beside it glides. */
function railSlot(shown: boolean, moving: Direction | null): string {
  const width = shown ? 'w-12' : 'w-0';
  const pace = moving === 'open' ? 'duration-enter' : 'duration-exit';
  const motion = moving ? `overflow-hidden transition-[width] ${pace}` : '';
  return `flex min-h-0 shrink-0 ${width} ${motion}`;
}

/** What a closed task list leaves beside the page at a laptop's width. */
function CollapsedRail({
  shown,
  moving,
  toggle,
  slotRef,
}: {
  shown: boolean;
  moving: Direction | null;
  toggle: ToggleProps;
  /** The rail's place, which the list's motion measures (`sidebarMotion.ts`). */
  slotRef: RefObject<HTMLDivElement>;
}) {
  const t = useT();
  const pathname = useSectionPath();
  return (
    <div ref={slotRef} className={railSlot(shown, moving)}>
      {shown ? (
        <div
          id="agents-rail"
          className="flex w-12 shrink-0 flex-col items-center border-r border-border bg-surface-muted pb-[calc(0.625rem+var(--ui-safe-bottom))]"
        >
          <div className="flex h-[52px] shrink-0 items-center">
            <SidebarToggleButton {...toggle} sidebarCollapsed />
          </div>
          <Tooltip content={t('sidebar.newTask')}>
            <Link
              href="/"
              prefetch
              onNavigate={() => returnToPage('/')}
              aria-label={t('sidebar.newTask')}
              aria-current={pathname === '/' ? 'page' : undefined}
              className={SIDEBAR_ICON_BUTTON}
            >
              <PencilIcon className="text-accent" />
            </Link>
          </Tooltip>
          <span className="flex-1" />
          <AccountMenu variant="header" />
        </div>
      ) : null}
    </div>
  );
}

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
  mobile,
  notices,
  rail,
  mobileSidebarOpen,
  onSidebarNavigate,
  onLeaveSidebar,
  toggle,
  settingsNavigation,
  adminNavigation,
}: {
  children: React.ReactNode;
  sidebarCollapsed: boolean;
  sidebarFrame: React.RefObject<HTMLDivElement>;
  sidebarToggle?: React.ReactNode;
  header?: React.ReactNode;
  /** The list lies under the page (`pageAside.ts`). */
  mobile: boolean;
  /** What the shell says over the page. */
  notices: React.ReactNode;
  rail?: React.ReactNode;
  mobileSidebarOpen: boolean;
  onSidebarNavigate: () => void;
  onLeaveSidebar: () => void;
  toggle: ToggleProps;
  settingsNavigation?: { backHref: string };
  adminNavigation?: { backHref: string };
}) {
  const { state } = useAuth();
  const { page, uncovered } = usePageAside(mobile, mobileSidebarOpen, sidebarFrame);
  const workspace = usePageEntrance<HTMLElement>(uncovered);
  const aside = asideClasses(mobile, mobileSidebarOpen, uncovered);
  const shownPath = useSectionPath();
  const opening = useOpening();
  // The frame is gone, and the parts that took its place have seen that it was there.
  useEffect(() => {
    if (opening) opening.current.drawn = false;
  }, [opening]);

  if (!hasAgentPermission(state.user?.agent_access, 'agent.use') && state.user) {
    return (
      <div className={`flex min-h-0 flex-1 flex-col ${PAGE_EDGES}`}>
        {header}
        {notices}
        <DeferredWaitlistPanel key={state.user.id} />
      </div>
    );
  }

  // Asked for once here, not by each page, and keyed by account. The phone's open task list hides
  // the page and any guide on it.
  return (
    <FirstRunProvider key={state.user?.id} userId={state.user?.id} pageHidden={mobileSidebarOpen}>
      <AgentReadProvider userId={state.user?.id}>
        <AgentChangeStream userId={state.user?.id} />
        <DeferredAgentNotifications />
        {mobile ? null : notices}
        <div className="flex min-h-0 flex-1 compact:relative compact:overflow-x-clip">
          {/* A row clicked in the list shows no focus ring when a key is pressed later;
              keyboard focus still does. */}
          <div
            ref={sidebarFrame}
            {...quietPointerFocus}
            inert={mobile && !mobileSidebarOpen}
            className={`flex min-h-0 shrink-0 ${aside.list}`}
            onClick={(event) => {
              if (mobileSidebarOpen && (event.target as HTMLElement).closest('a[href]'))
                onSidebarNavigate();
            }}
          >
            <AgentsSidebar
              collapsed={mobile ? !uncovered : sidebarCollapsed}
              phone={mobile}
              headerAction={sidebarToggle}
              settingsNavigation={settingsNavigation}
              adminNavigation={adminNavigation}
            />
          </div>
          {rail}
          <div
            ref={page}
            inert={mobileSidebarOpen}
            className={`flex min-h-0 min-w-0 flex-1 flex-col ${pageClasses(shownPath)} ${aside.page}`}
          >
            {header}
            {mobile ? notices : null}
            <main
              ref={workspace}
              id="agents-workspace"
              tabIndex={-1}
              className="min-h-0 min-w-0 flex-1 overflow-y-auto bg-surface pb-safe-b pr-safe-r outline-none"
            >
              <SectionStage>{children}</SectionStage>
            </main>
          </div>
          {mobileSidebarOpen ? (
            <PageStrip {...toggle} onToggleSidebar={onLeaveSidebar} className={aside.strip} />
          ) : null}
        </div>
      </AgentReadProvider>
    </FirstRunProvider>
  );
}

export default function AgentsLayout({ children }: { children: React.ReactNode }) {
  const { state } = useAuth();
  const [shortcuts] = useKeyboardShortcuts(state.user?.id);
  const pathname = usePathname();
  const path = pathname ?? '';
  const search = useSearchParams().toString();
  // The sidebar changes with the page: at the click, for a section being opened.
  const shownPath = useSectionPath();
  const onSettings = isSettingsPath(shownPath);
  const onAdmin = showsAdminSections(shownPath, state.user?.agent_access);
  // Before the account menu can open Admin.
  const administers = hasAgentPermission(state.user?.agent_access, 'agent.admin');
  useLoadWhen(administers, DeferredAdminSidebar);
  useLoadWhen(administers, DeferredAdminOutline);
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
  // One remembered choice for every area, Admin included.
  const collapsed = mobile ? !mobileSidebarOpen : sidebarCollapsed;
  const motion = useSidebarMotion(collapsed, !mobile);
  const startMotion = motion.start;
  const chrome = shellChrome({
    mobile,
    collapsed,
    hasList: hasAgentPermission(state.user?.agent_access, 'agent.use'),
    closing: motion.closing,
  });

  // The fold is not made under a reader using the list, and never remembered as the reader's
  // choice.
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
    // A portaled modal stays visible when the workspace is hidden: keep its focus cycle intact.
    if (
      [...document.querySelectorAll('[aria-modal="true"], dialog[open]')].some(
        (dialog) => !dialog.closest('[hidden], [aria-hidden="true"]'),
      )
    ) {
      return;
    }
    if (mobile) {
      if (mobileSidebarOpen) closeMobileSidebar();
      else setMobileSidebarOpen(true);
      return;
    }
    // The toggle is drawn anew in the list or the rail; a reader who pressed it from the keyboard
    // stays on it.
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
    const query = window.matchMedia(COMPACT_QUERY);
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

  useEffect(() => setMobileSidebarOpen(false), [pathname]);

  useEffect(() => {
    if (!mobileSidebarOpen) return;
    document
      .getElementById('agents-sidebar')
      ?.querySelector<HTMLElement>(
        '[data-list-start], a[href], button:not([disabled]), input:not([disabled])',
      )
      ?.focus();
  }, [mobileSidebarOpen]);
  const leaveMobileSidebar = () => {
    setMobileSidebarOpen(false);
    // The page takes no focus until the commit that closes the list.
    window.requestAnimationFrame(() => document.getElementById('agents-sidebar-toggle')?.focus());
  };
  useEscape(mobileSidebarOpen, 'pane', leaveMobileSidebar);
  useBackCloses(mobileSidebarOpen, leaveMobileSidebar);

  // Read after mount so the server-rendered shell and the first client render agree.
  useEffect(() => {
    try {
      // A page's effects run first: a sandbox that started as it opened has already folded the
      // list.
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
      if (!event.repeat) toggleSidebar();
    };

    window.addEventListener('keydown', handleKeyDown);
    return () => window.removeEventListener('keydown', handleKeyDown);
  }, [toggleSidebar, shortcuts.sidebar]);

  const toggle: ToggleProps = {
    shortcut: shortcuts.sidebar,
    settings: onSettings,
    admin: onAdmin,
    onToggleSidebar: toggleSidebar,
  };
  const opening = useRef<Opening>({ drawn: false, typed: null });
  const [barPlace, setBarPlace] = useState<HTMLDivElement | null>(null);
  const header = chrome.header ? (
    <AgentsHeader chrome={chrome} toggle={toggle} pageRef={setBarPlace} />
  ) : null;

  return (
    <SessionSwitchWatcher>
      <OpeningContext.Provider value={opening}>
        <ProtectedRoute
          opening={
            <OpeningShell
              userId={state.user?.id}
              pathname={path}
              hasList={chrome.hasList}
              taskList={!onSettings && !onAdmin}
            />
          }
          signedOut={signedOutView(path)}
          unavailable={areaOf(path) === 'admin' ? <DeferredAdminSessionOutage /> : undefined}
        >
          {/* Not in the account menu, which unmounts with the task list; the list's link handler
            would also close the phone's drawer on a link tapped in About. */}
          <AboutProvider>
            <div className={SHELL_FRAME}>
              {/* `not-sr-only` also sets the padding to 0, so the padding comes with the focus
                too. */}
              <a
                href="#agents-workspace"
                onClick={closeMobileSidebar}
                className="ui-focus-ring sr-only z-[60] rounded-lg bg-surface font-medium text-foreground shadow-card focus:not-sr-only focus:absolute focus:left-3 focus:top-3 focus:px-4 focus:py-3"
              >
                {t('nav.skipToWorkspace')}
              </a>
              <PhoneBarPlace value={barPlace}>
                <AgentsShell
                  {...sidebarNavigation(
                    { settings: onSettings, admin: onAdmin },
                    chatReturn.userId === state.user?.id ? chatReturn.href : '/',
                  )}
                  sidebarCollapsed={collapsed && !motion.closing}
                  sidebarFrame={motion.frameRef}
                  header={header}
                  mobile={mobile}
                  notices={
                    <>
                      <ReconnectingNotice />
                      <DeferredNewVersionNotice />
                    </>
                  }
                  rail={
                    chrome.rail ? (
                      <CollapsedRail
                        shown={collapsed}
                        moving={motion.direction}
                        toggle={toggle}
                        slotRef={motion.railRef}
                      />
                    ) : undefined
                  }
                  sidebarToggle={
                    chrome.listTopRow ? (
                      collapsed ? (
                        // On its way out: the live toggle is already in the rail.
                        <SidebarToggleGhost />
                      ) : (
                        <SidebarToggleButton {...toggle} sidebarCollapsed={false} />
                      )
                    ) : undefined
                  }
                  mobileSidebarOpen={mobileSidebarOpen}
                  onSidebarNavigate={closeMobileSidebar}
                  onLeaveSidebar={leaveMobileSidebar}
                  toggle={toggle}
                >
                  <SidebarMotionSignal.Provider value={motion.signal}>
                    <SidebarFold.Provider value={foldForSandbox}>{children}</SidebarFold.Provider>
                  </SidebarMotionSignal.Provider>
                </AgentsShell>
              </PhoneBarPlace>
            </div>
          </AboutProvider>
        </ProtectedRoute>
      </OpeningContext.Provider>
    </SessionSwitchWatcher>
  );
}
