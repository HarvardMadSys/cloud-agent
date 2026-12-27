'use client';

import { useId, useRef, useState, type KeyboardEvent } from 'react';
import { useT } from '@/components/providers';
import {
  MENU_ACTIONS,
  MENU_POSITIONED,
  MENU_ROW,
  MENU_ROW_DESTRUCTIVE,
} from '@/components/ui/menuStyles';
import { usePopupMenu } from '@/components/ui/usePopupMenu';
import { MoreIcon, TrashIcon } from '@/components/ui/icons';
import type { SidebarProject } from '../useAgentProjects';
import { SidebarProjectModals, useSidebarProjectModals } from './useSidebarProjectModals';
import { SIDEBAR_ROW_ICON_BUTTON } from './sidebarIconButton';

export function ProjectFolderMenu({
  projectName,
  folder,
  onChanged,
}: {
  projectName: string;
  folder: SidebarProject;
  onChanged: () => void;
}) {
  const [open, setOpen] = useState(false);
  const modals = useSidebarProjectModals(onChanged);
  const t = useT();
  const trigger = useRef<HTMLButtonElement>(null);
  const menu = useRef<HTMLDivElement>(null);
  const menuId = useId();
  const popup = usePopupMenu({
    open,
    onOpenChange: setOpen,
    triggerRef: trigger,
    menuRef: menu,
    placement: { gap: 4, width: 216, maxWidth: 260, preferredHeight: 152, maxHeight: 220 },
  });
  const contain = (handle: (event: KeyboardEvent<HTMLElement>) => void) =>
    function handled(event: KeyboardEvent<HTMLElement>) {
      handle(event);
      if (event.defaultPrevented) event.stopPropagation();
    };
  const label = t('sidebar.moreActions', { title: projectName });
  const choose = (action: () => void) => () => {
    setOpen(false);
    trigger.current?.focus();
    action();
  };

  return (
    <>
      <button
        ref={trigger}
        type="button"
        data-row-action
        aria-label={label}
        title={t('sidebar.moreActionsTask')}
        aria-haspopup="menu"
        aria-expanded={open}
        aria-controls={open ? menuId : undefined}
        onClick={() => setOpen(!open)}
        onKeyDown={contain(popup.triggerKeyDown)}
        className={`${SIDEBAR_ROW_ICON_BUTTON} opacity-0 focus:opacity-100 group-hover:opacity-100 group-focus-within:opacity-100 max-md:h-11 max-md:w-11 max-md:opacity-100 [@media(pointer:coarse)]:opacity-100`}
      >
        <MoreIcon />
      </button>
      {open ? (
        <div
          ref={menu}
          id={menuId}
          role="menu"
          aria-label={label}
          title=""
          data-row-action
          style={popup.style}
          className={`${MENU_ACTIONS} ${MENU_POSITIONED}`}
          onKeyDown={contain(popup.onKeyDown)}
        >
          <button
            type="button"
            role="menuitem"
            tabIndex={-1}
            className={MENU_ROW}
            onClick={choose(() => modals.openEdit(folder, 'repositories'))}
          >
            {t('projects.settingsAction')}
          </button>
          <button
            type="button"
            role="menuitem"
            tabIndex={-1}
            className={MENU_ROW}
            onClick={choose(() => modals.openEdit(folder, 'environment'))}
          >
            {t('projects.environmentAction')}
          </button>
          <button
            type="button"
            role="menuitem"
            tabIndex={-1}
            className={MENU_ROW_DESTRUCTIVE}
            onClick={choose(() => modals.openDelete(folder))}
          >
            <TrashIcon />
            {t('projects.deleteAction')}
          </button>
        </div>
      ) : null}
      <SidebarProjectModals modals={modals} />
    </>
  );
}
