'use client';

import { useId, useRef, useState, type ReactNode, type RefObject } from 'react';
import { useT } from '@/components/providers';
import {
  MENU_HEADING,
  MENU_ROW,
  MENU_ROW_SELECTED,
  MENU_ACTIONS,
  MENU_DIVIDER,
  MENU_POSITIONED,
} from '@/components/ui/menuStyles';
import { usePopupMenu } from '@/components/ui/usePopupMenu';
import { Tooltip } from '@/components/ui/Tooltip';
import { CheckIcon } from '@/components/ui/icons';
import { SIDEBAR_ICON_BUTTON } from './sidebarIconButton';
import { DEFAULT_PREFERENCES, type SidebarPreferences } from './sidebarPreferences';

const FIELDS = [
  {
    field: 'group',
    label: 'sidebar.groupBy',
    options: [
      ['project', 'sidebar.byProject'],
      ['flat', 'sidebar.inOneList'],
    ],
  },
  {
    field: 'order',
    label: 'sidebar.orderBy',
    options: [
      ['manual', 'sidebar.manual'],
      ['updated', 'sidebar.lastUpdated'],
    ],
  },
] as const;

/** Whether the list's grouping or order is not the default one, given as `usual`. */
export function viewChanged(
  value: SidebarPreferences,
  usual: Pick<SidebarPreferences, 'group' | 'order'> = DEFAULT_PREFERENCES,
): boolean {
  return value.group !== usual.group || value.order !== usual.order;
}

/** The list's grouping and order, in the search panel, since most readers set them once. */
export function SidebarViewMenu({
  value,
  onChange,
  usual,
  triggerRef,
  more,
}: {
  value: SidebarPreferences;
  onChange: (field: 'group' | 'order', value: string) => void;
  /** The default view, where it is another. */
  usual?: Pick<SidebarPreferences, 'group' | 'order'>;
  triggerRef?: RefObject<HTMLButtonElement>;
  /** Rows after these. */
  more?: (close: () => void) => ReactNode;
}) {
  const t = useT();
  const id = useId();
  const own = useRef<HTMLButtonElement>(null);
  const trigger = triggerRef ?? own;
  const menu = useRef<HTMLDivElement>(null);
  const [open, setOpen] = useState(false);
  const changed = viewChanged(value, usual);
  const popup = usePopupMenu({
    open,
    onOpenChange: setOpen,
    triggerRef: trigger,
    menuRef: menu,
    placement: {
      gap: 6,
      width: 220,
      maxWidth: 260,
      preferredHeight: more ? 340 : 240,
      maxHeight: 400,
    },
    initialFocus: 'selected',
  });
  return (
    <>
      <Tooltip content={t('sidebar.viewOptions')}>
        <button
          ref={trigger}
          type="button"
          aria-label={t('sidebar.viewOptions')}
          aria-haspopup="menu"
          aria-expanded={open}
          aria-controls={open ? id : undefined}
          className={`${SIDEBAR_ICON_BUTTON} ${changed ? 'text-foreground' : ''}`}
          onClick={() => setOpen((current) => !current)}
          onKeyDown={popup.triggerKeyDown}
        >
          <svg
            width="16"
            height="16"
            viewBox="0 0 24 24"
            fill="none"
            stroke="currentColor"
            strokeWidth="1.8"
            aria-hidden="true"
          >
            <path d="M3 6h7m4 0h7M3 12h12m4 0h2M3 18h3m4 0h11" />
            <circle cx="12" cy="6" r="2" />
            <circle cx="17" cy="12" r="2" />
            <circle cx="8" cy="18" r="2" />
          </svg>
        </button>
      </Tooltip>
      {open ? (
        <div
          ref={menu}
          id={id}
          role="menu"
          aria-label={t('sidebar.viewOptions')}
          style={popup.style}
          className={`${MENU_ACTIONS} ${MENU_POSITIONED}`}
          onKeyDown={popup.onKeyDown}
        >
          {FIELDS.map(({ field, label, options }, index) => (
            <div role="group" aria-label={t(label)} key={field}>
              {index > 0 ? <div className={MENU_DIVIDER} role="presentation" /> : null}
              <div className={MENU_HEADING}>{t(label)}</div>
              {options.map(([option, optionLabel]) => {
                const checked = value[field] === option;
                return (
                  <button
                    key={option}
                    role="menuitemradio"
                    aria-checked={checked}
                    tabIndex={-1}
                    className={checked ? MENU_ROW_SELECTED : MENU_ROW}
                    onClick={() => {
                      onChange(field, option);
                      setOpen(false);
                      trigger.current?.focus();
                    }}
                  >
                    <span className="min-w-0 flex-1 truncate">{t(optionLabel)}</span>
                    {checked ? <CheckIcon /> : null}
                  </button>
                );
              })}
            </div>
          ))}
          {more ? (
            <>
              <div className={MENU_DIVIDER} role="presentation" />
              {more(() => setOpen(false))}
            </>
          ) : null}
        </div>
      ) : null}
    </>
  );
}
