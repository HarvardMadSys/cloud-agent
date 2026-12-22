'use client';

import { useId, useRef, useState } from 'react';
import type { SkillSummaryApi } from '@/lib/api/skills';
import {
  MENU_POSITIONED,
  MENU_ROW,
  MENU_ROW_DESTRUCTIVE,
  MENU_ACTIONS,
} from '@/components/ui/menuStyles';
import { usePopupMenu } from '@/components/ui/usePopupMenu';
import { SettingsRow, Switch } from '@/components/features/settings/layout';

export const SOURCE_LABELS = {
  created: 'Created by you',
  uploaded: 'Uploaded file',
  github: 'GitHub',
};
export type SkillAction = 'view' | 'edit' | 'remove';

function addedLabel(iso: string): string | null {
  const date = new Date(iso);
  if (!Number.isFinite(date.getTime())) return null;
  const today = new Date();
  const day = (value: Date) => Date.UTC(value.getFullYear(), value.getMonth(), value.getDate());
  const days = Math.max(0, Math.round((day(today) - day(date)) / 86_400_000));
  return days === 0 ? 'Added today' : days === 1 ? 'Added yesterday' : `Added ${days} days ago`;
}

/** Keep library content flexible and its controls fixed, even with long imported descriptions. */
export function SkillRow({
  skill,
  busy,
  onToggle,
  onAction,
}: {
  skill: SkillSummaryApi;
  /** A skill's default is being saved; the switch ignores a press meanwhile. */
  busy: boolean;
  onToggle: () => void;
  onAction: (action: SkillAction) => void;
}) {
  const [open, setOpen] = useState(false);
  const trigger = useRef<HTMLButtonElement>(null);
  const menu = useRef<HTMLDivElement>(null);
  const id = useId();
  const added = addedLabel(skill.created_at);
  const popup = usePopupMenu({
    open,
    onOpenChange: setOpen,
    triggerRef: trigger,
    menuRef: menu,
    placement: { gap: 4, width: 176, maxWidth: 240, preferredHeight: 180, maxHeight: 320 },
  });

  function close() {
    setOpen(false);
    trigger.current?.focus();
  }

  const actions: { action: SkillAction; label: string }[] = [
    { action: 'view', label: 'View details' },
    ...(skill.source === 'github' ? [] : [{ action: 'edit' as const, label: 'Edit skill' }]),
    { action: 'remove', label: 'Remove skill' },
  ];

  return (
    <SettingsRow
      as="li"
      mono
      title={
        <button
          type="button"
          onClick={() => onAction('view')}
          aria-label={`View ${skill.name}`}
          className="ui-focus-ring rounded-sm text-left hover:underline"
        >
          {skill.name}
        </button>
      }
      description={
        <>
          <span className="block truncate">
            {SOURCE_LABELS[skill.source]} · {skill.description}
          </span>
          {added ? (
            <time
              dateTime={skill.created_at}
              title={new Date(skill.created_at).toLocaleString()}
              className="block"
            >
              {added}
            </time>
          ) : null}
        </>
      }
    >
      <span
        aria-hidden="true"
        title="Automatically enable skills in new tasks"
        className="text-[13px] leading-5 text-secondary"
      >
        Auto-use
      </span>
      <Switch
        aria-label={`Auto-use ${skill.name} in new tasks`}
        checked={skill.default_enabled}
        onChange={onToggle}
        busy={busy}
      />
      <div className="relative">
        <button
          ref={trigger}
          type="button"
          aria-label={`Manage ${skill.name}`}
          title={`Manage ${skill.name}`}
          aria-haspopup="menu"
          aria-expanded={open}
          aria-controls={open ? id : undefined}
          onClick={() => setOpen(!open)}
          onKeyDown={popup.triggerKeyDown}
          className="ui-icon-button ui-button-ghost min-h-8 min-w-8 [@media(pointer:coarse)]:min-h-11 [@media(pointer:coarse)]:min-w-11"
        >
          <svg aria-hidden="true" width="16" height="16" viewBox="0 0 24 24" fill="currentColor">
            <circle cx="5" cy="12" r="1.75" />
            <circle cx="12" cy="12" r="1.75" />
            <circle cx="19" cy="12" r="1.75" />
          </svg>
        </button>
        {open ? (
          <div
            id={id}
            ref={menu}
            role="menu"
            aria-label={`Manage ${skill.name}`}
            style={popup.style}
            className={`${MENU_ACTIONS} ${MENU_POSITIONED} w-44`}
            onKeyDown={popup.onKeyDown}
          >
            {actions.map(({ action, label }) => (
              <button
                key={action}
                type="button"
                role="menuitem"
                tabIndex={-1}
                onClick={() => {
                  close();
                  onAction(action);
                }}
                className={action === 'remove' ? MENU_ROW_DESTRUCTIVE : MENU_ROW}
              >
                {label}
              </button>
            ))}
          </div>
        ) : null}
      </div>
    </SettingsRow>
  );
}
