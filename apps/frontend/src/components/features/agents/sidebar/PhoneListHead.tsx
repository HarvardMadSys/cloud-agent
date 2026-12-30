'use client';

import { useRef, useState } from 'react';
import { useT } from '@/components/providers';
import { MENU_ROW, MENU_ROW_SELECTED } from '@/components/ui/menuStyles';
import { SectionLink } from '../SectionLink';
import { AccountMenu } from './AccountMenu';
import { AddWorkspaceIcon, WorkspacePicker } from './AddWorkspace';
import { ArchiveIcon } from './ArchiveControls';
import { PHONE_VIEW, type SidebarPreferences } from './sidebarPreferences';
import { SidebarViewMenu } from './SidebarViewMenu';

/**
 * The first row of a phone's task list, as tall as the bar of the page beside it. Its menu has the
 * list's view, and what is used now and then: a new project and the archived tasks.
 */
export function PhoneListHead({
  view,
  onViewChange,
  projects,
  onAddProject,
  atArchived,
}: {
  view: SidebarPreferences;
  onViewChange: (field: 'group' | 'order', value: string) => void;
  /** The projects the list has. */
  projects: string[];
  onAddProject: (repo: string) => void;
  atArchived: boolean;
}) {
  const t = useT();
  const viewButton = useRef<HTMLButtonElement>(null);
  const [adding, setAdding] = useState(false);
  return (
    <div className="flex h-[52px] shrink-0 items-center gap-1 pl-4 pr-2">
      {/* It takes the focus as the list opens. */}
      <h2
        data-list-start=""
        tabIndex={-1}
        className="min-w-0 flex-1 truncate text-[20px] font-semibold tracking-tight text-foreground outline-none"
      >
        {t('sidebar.tasks')}
      </h2>
      <SidebarViewMenu
        value={view}
        usual={PHONE_VIEW}
        onChange={onViewChange}
        triggerRef={viewButton}
        more={(close) => (
          <>
            <button
              type="button"
              role="menuitem"
              tabIndex={-1}
              className={MENU_ROW}
              onClick={() => {
                close();
                setAdding(true);
              }}
            >
              <AddWorkspaceIcon />
              {t('sidebar.addWorkspace')}
            </button>
            <SectionLink
              href="/archived"
              role="menuitem"
              tabIndex={-1}
              aria-current={atArchived ? 'page' : undefined}
              className={atArchived ? MENU_ROW_SELECTED : MENU_ROW}
              onClick={close}
            >
              <ArchiveIcon name="archive" />
              {t('sidebar.archived')}
            </SectionLink>
          </>
        )}
      />
      <AccountMenu variant="header" />
      {adding ? (
        <WorkspacePicker
          existing={projects}
          trigger={viewButton}
          onSelect={onAddProject}
          onClose={() => {
            setAdding(false);
            viewButton.current?.focus();
          }}
        />
      ) : null}
    </div>
  );
}
