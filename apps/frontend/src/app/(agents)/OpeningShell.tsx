'use client';

import { Spinner } from '@/components/ui/Spinner';
import { useContext, useLayoutEffect } from 'react';
import { NewTaskOpening } from '@/components/features/agents/composer/NewTaskOpening';
import { OpeningContext } from '@/components/features/agents/opening';
import { PaneSeam } from '@/components/features/agents/PaneResizer';
import { BarOutline, BarTitleOutline } from '@/components/ui/phoneBar';
import { AccountMenuOutline } from '@/components/features/agents/sidebar/AccountMenu';
import { AddWorkspaceIcon } from '@/components/features/agents/sidebar/AddWorkspace';
import { SidebarBrand } from '@/components/features/agents/sidebar/SidebarBrand';
import {
  ArchivedTasksLink,
  NewTaskLink,
  ProjectsHeading,
} from '@/components/features/agents/sidebar/sidebarParts';
import { SIDEBAR_ICON_BUTTON } from '@/components/features/agents/sidebar/sidebarIconButton';
import { isChatPath, isSettingsPath, USAGE_PATH } from '@/lib/appPaths';
import { OPENING_SIDEBAR_WIDTH } from '@/lib/sidebarPlace';
import { PencilIcon, SearchIcon } from '@/components/ui/icons';
import { pageClasses, SHELL_FRAME, ShellHeader, SidebarToggleGhost } from './shellChrome';

// The frame of the app as the server draws it for a signed-in request: what is the same for every
// account, in the shell's own geometry, so that nothing moves when the shell takes its place. The
// shell itself cannot be rendered there: its parts read storage and the window as they first
// render.
//
// What the server cannot know is left to CSS: the phone's layout to the breakpoint, and the task
// list's width and fold to what the boot script put on `<html>` (`lib/sidebarPlace.ts`).

/** Shown while the reader keeps the task list open. */
const LIST_OPEN = 'compact:hidden [[data-sidebar=collapsed]_&]:hidden';
/** Shown while it is folded to the rail. */
const LIST_FOLDED = 'hidden [[data-sidebar=collapsed]_&]:flex compact:!hidden';

function SidebarFrame({ tasks, current }: { tasks: boolean; current: 'new' | 'archived' | null }) {
  return (
    <>
      <aside
        style={{ width: OPENING_SIDEBAR_WIDTH }}
        className={`flex min-h-0 shrink-0 flex-col bg-surface-muted pb-safe-b ${LIST_OPEN}`}
      >
        <SidebarBrand action={<SidebarToggleGhost />} />
        <div className="min-h-0 flex-1 overflow-hidden px-2 pb-2">
          {tasks ? (
            <>
              <NewTaskLink current={current === 'new'} />
              <ProjectsHeading>
                <span aria-hidden="true" className={SIDEBAR_ICON_BUTTON}>
                  <SearchIcon />
                </span>
                <span aria-hidden="true" className={SIDEBAR_ICON_BUTTON}>
                  <AddWorkspaceIcon />
                </span>
              </ProjectsHeading>
            </>
          ) : null}
        </div>
        <div className="shrink-0 px-2 pb-2">
          {tasks ? <ArchivedTasksLink current={current === 'archived'} /> : null}
          <div aria-hidden="true" className="mx-2 my-2 h-px bg-border" />
          <AccountMenuOutline variant="sidebar" />
        </div>
      </aside>
      <PaneSeam className={LIST_OPEN} />
    </>
  );
}

function RailFrame() {
  return (
    <div
      className={`w-12 shrink-0 flex-col items-center border-r border-border bg-surface-muted pb-[calc(0.625rem+var(--ui-safe-bottom))] ${LIST_FOLDED}`}
    >
      <div className="flex h-[52px] shrink-0 items-center">
        <SidebarToggleGhost />
      </div>
      <span aria-hidden="true" className={SIDEBAR_ICON_BUTTON}>
        <PencilIcon className="text-accent" />
      </span>
      <span className="flex-1" />
      <AccountMenuOutline variant="header" />
    </div>
  );
}

function Waiting() {
  return (
    <div className="flex h-full items-center justify-center">
      <Spinner size="lg" />
    </div>
  );
}

/** What a phone's bar has in place of the app's name. */
function barOutline(pathname: string) {
  if (isSettingsPath(pathname) || pathname === USAGE_PATH || pathname === '/archived')
    return <BarTitleOutline />;
  return isChatPath(pathname) && pathname !== '/' ? <BarOutline /> : null;
}

export function OpeningShell({
  userId,
  pathname,
  hasList,
  taskList,
}: {
  userId: string | undefined;
  pathname: string;
  /** False for an account without Agent use, which has the header alone. */
  hasList: boolean;
  /** Whether the list is the task list, not the sections of the settings or admin pages. */
  taskList: boolean;
}) {
  const opening = useContext(OpeningContext);
  useLayoutEffect(() => {
    if (opening) opening.current.drawn = true;
  }, [opening]);
  return (
    <div className={`ui-opening ${SHELL_FRAME} ${pageClasses(pathname)}`}>
      <ShellHeader
        className={hasList ? 'hidden compact:flex' : ''}
        toggle={hasList ? <SidebarToggleGhost phone settings={isSettingsPath(pathname)} /> : null}
        account={<AccountMenuOutline variant="header" />}
        page={barOutline(pathname)}
      />
      {hasList ? (
        <div className="flex min-h-0 flex-1">
          <SidebarFrame
            tasks={taskList}
            current={pathname === '/' ? 'new' : pathname === '/archived' ? 'archived' : null}
          />
          <RailFrame />
          <div className="flex min-h-0 min-w-0 flex-1 flex-col">
            <main className="min-h-0 min-w-0 flex-1 overflow-y-auto bg-surface pb-safe-b pr-safe-r">
              {pathname === '/' ? <NewTaskOpening userId={userId} /> : <Waiting />}
            </main>
          </div>
        </div>
      ) : (
        <Waiting />
      )}
      {/* Last, so that the frame shows once all of it has arrived. */}
      <span hidden className="ui-opening-end" />
    </div>
  );
}
