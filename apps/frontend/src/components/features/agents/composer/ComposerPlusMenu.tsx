'use client';

import { useEffect, useId, useRef, useState } from 'react';
import { useT } from '@/components/providers';
import { SkillIcon } from '../skills/SkillDialog';
import { GoalIcon } from '../goal/GoalIcon';
import { McpSubmenu } from '../mcp/McpSubmenu';
import { SshSubmenu } from '../ssh/SshSubmenu';
import type { ComposerSsh } from '../ssh/useComposerSsh';
import type { McpChoice } from '../mcp/useComposerMcp';
import { useAnchoredPopover } from '@/components/ui/anchoredPopover';
import { menuRowClass } from '@/components/ui/menuStyles';
import { Tooltip, type TooltipSide } from '@/components/ui/Tooltip';
import {
  COMPOSER_POPOVER_SURFACE,
  COMPOSER_MENU_HEADING,
  COMPOSER_MENU_ROW,
  COMPOSER_MENU_DETAIL,
  iconButtonSize,
  iconButtonTone,
} from './composerMenuStyles';
import { useSubmenuFocus } from './useSubmenuFocus';

// The composer's one attach point.
//
// The control row used to carry Skills next to the repository, branch, agent,
// model and reasoning pickers. Those five each take exactly one value and are
// always meaningful, so they are always visible. Skills is zero-or-more and
// most tasks carry none — a different kind of choice wearing the same kind of
// control. This menu is where that second kind lives.
//
// The upload item opens the operating system's own file picker rather than a
// dialog of our own. A picker we drew would be a second thing to learn, a
// second thing to make accessible, and a second thing to keep working; the
// native one is already all three.
//
// One item, not two. A file input chooses files *or* a directory, never both —
// the directory variant needs `webkitdirectory`, which turns the dialog into a
// folder-only chooser — so offering both as clickable items meant two rows for
// what reads as one action. Files are the common case and get the click;
// a folder is dropped onto the composer, which takes files and folders in the
// same gesture.
//
// The menu is a fixed-width popover on its button (`useAnchoredPopover`):
// below it when the menu fits there, else on the side with more room, kept
// inside the window, and scrolling when the window is too short for it. It
// spanned the composer's width once, and on a laptop screen its last rows
// could only be reached by scrolling the menu.

/**
 * The menu's width, and where it starts to scroll. `preferredHeight` is above
 * the height of every row, touch-sized ones included: with less room than that
 * below, the menu opens on the side with more.
 */
const MENU_PLACEMENT = {
  gap: 4,
  margin: 6,
  width: 280,
  maxHeight: 480,
  preferredHeight: 400,
} as const;

/**
 * A group's label. The rows' own padding already separates the groups, and
 * without more the whole menu fits above New task's box on a laptop screen.
 */
const GROUP_HEADING = `${COMPOSER_MENU_HEADING} !pb-0.5 !pt-1`;

/** In the new task's toolbar the plus is 16px, drawn on its own grid. */
function PlusIcon({ toolbar }: { toolbar?: boolean }) {
  if (toolbar) {
    return (
      <svg
        viewBox="0 0 16 16"
        fill="none"
        stroke="currentColor"
        strokeWidth={1.4}
        aria-hidden="true"
        className="h-4 w-4"
      >
        <path strokeLinecap="round" d="M8 3v10M3 8h10" />
      </svg>
    );
  }
  return (
    <svg
      viewBox="0 0 24 24"
      fill="none"
      stroke="currentColor"
      strokeWidth={1.8}
      aria-hidden="true"
      className="h-[15px] w-[15px]"
    >
      <path strokeLinecap="round" d="M12 5v14M5 12h14" />
    </svg>
  );
}

function McpIcon() {
  return (
    <svg
      viewBox="0 0 24 24"
      fill="none"
      stroke="currentColor"
      strokeWidth={1.6}
      aria-hidden="true"
      className="h-[17px] w-[17px] shrink-0"
    >
      <path
        strokeLinecap="round"
        strokeLinejoin="round"
        d="M9 3v4m6-4v4M5 7h14v5a7 7 0 0 1-14 0V7Zm7 12v2"
      />
    </svg>
  );
}

/** The glyph Settings gives its Plugins page; the plug above is for MCP servers. */
function PluginIcon() {
  return (
    <svg
      viewBox="0 0 24 24"
      fill="none"
      stroke="currentColor"
      strokeWidth={1.6}
      aria-hidden="true"
      className="h-[17px] w-[17px] shrink-0"
    >
      <path
        strokeLinecap="round"
        strokeLinejoin="round"
        d="M3 3h7v7H3zM14 3h7v7h-7zM3 14h7v7H3zM17.5 14v7M14 17.5h7"
      />
    </svg>
  );
}

function SshIcon() {
  return (
    <svg
      viewBox="0 0 24 24"
      fill="none"
      stroke="currentColor"
      strokeWidth={1.6}
      aria-hidden="true"
      className="h-[17px] w-[17px] shrink-0"
    >
      <rect x="3" y="4" width="18" height="7" rx="2" />
      <rect x="3" y="13" width="18" height="7" rx="2" />
      <path strokeLinecap="round" d="M7 7.5h.01M7 16.5h.01" />
    </svg>
  );
}

function EnvironmentIcon() {
  return (
    <svg
      viewBox="0 0 24 24"
      fill="none"
      stroke="currentColor"
      strokeWidth={1.6}
      aria-hidden="true"
      className="h-[17px] w-[17px] shrink-0"
    >
      <rect x="3" y="5" width="18" height="14" rx="3" />
      <path strokeLinecap="round" strokeLinejoin="round" d="m7 9 3 3-3 3m6 0h4" />
    </svg>
  );
}

function ChevronIcon() {
  return (
    <svg
      viewBox="0 0 20 20"
      fill="none"
      stroke="currentColor"
      strokeWidth={1.6}
      aria-hidden="true"
      className="h-3.5 w-3.5 shrink-0 text-muted"
    >
      <path strokeLinecap="round" strokeLinejoin="round" d="m8 6 4 4-4 4" />
    </svg>
  );
}

function PaperclipIcon() {
  return (
    <svg
      viewBox="0 0 24 24"
      fill="none"
      stroke="currentColor"
      strokeWidth={1.6}
      aria-hidden="true"
      className="h-[17px] w-[17px] shrink-0"
    >
      <path
        strokeLinecap="round"
        strokeLinejoin="round"
        d="M21.4 11.1 12.3 20a5.5 5.5 0 0 1-7.8-7.8l9.2-9.1a3.7 3.7 0 0 1 5.2 5.2l-9.2 9.1a1.8 1.8 0 0 1-2.6-2.6l8.5-8.4"
      />
    </svg>
  );
}

/** A blocked MCP row reads as inert; an available one is an ordinary action. */
function mcpRowClass(blocked: boolean): string {
  return blocked ? menuRowClass({ disabled: true }) : COMPOSER_MENU_ROW;
}

/** Whether the open submenu's list is still being read. */
function listLoading(
  submenu: 'mcp' | 'ssh' | null,
  lists: Record<'mcp' | 'ssh', { loading: boolean } | undefined>,
): boolean {
  return submenu !== null && Boolean(lists[submenu]?.loading);
}

/** ``action`` run after the menu closes, or nothing when there is no action. */
function afterClosing(action: (() => void) | undefined, closeMenu: () => void) {
  if (!action) return undefined;
  return () => {
    closeMenu();
    action();
  };
}

export function ComposerPlusMenu({
  onFiles,
  onOpenSkills,
  skillSummary,
  goalSummary,
  onOpenGoal,
  mcp,
  mcpBlockedReason,
  onMcpPermissions,
  ssh,
  onOpenPlugins,
  pluginSummary,
  onOpenEnvironment,
  environmentSummary,
  onOpen,
  disabled = false,
  tooltipSide,
  toolbar,
}: {
  onFiles?: (files: File[]) => void;
  onOpenSkills: () => void;
  /** The number selected, or a note while defaults load. */
  skillSummary: string;
  /** The description beside Goal, shared with the slash-command menu. */
  goalSummary: string;
  onOpenGoal: () => void;
  mcp?: {
    choices: McpChoice[];
    loading: boolean;
    error: string | null;
    count: number;
    reload: () => void;
    toggle: (connection: McpChoice['connection'], on: boolean) => void;
  };
  mcpBlockedReason?: string;
  /** Opens the conversation's per-tool permissions; absent hides the action. */
  onMcpPermissions?: () => void;
  /** The owner's SSH servers this chat can reach; absent hides the row. */
  ssh?: ComposerSsh;
  onOpenPlugins?: () => void;
  pluginSummary?: string;
  onOpenEnvironment?: () => void;
  environmentSummary?: string;
  onOpen?: () => void;
  disabled?: boolean;
  /** Where the button's tooltip goes when it fits: away from the controls beside it. */
  tooltipSide?: TooltipSide;
  /** In the new task's toolbar, at its controls' height. */
  toolbar?: boolean;
}) {
  const t = useT();
  const id = useId();
  const [open, setOpen] = useState(false);
  const [submenu, setSubmenu] = useState<'mcp' | 'ssh' | null>(null);
  const trigger = useRef<HTMLButtonElement>(null);
  const mcpTrigger = useRef<HTMLButtonElement>(null);
  const sshTrigger = useRef<HTMLButtonElement>(null);
  const menu = useRef<HTMLDivElement>(null);
  const filePicker = useRef<HTMLInputElement>(null);
  const wasSubmenu = useRef<'mcp' | 'ssh' | null>(null);
  const openAtEnd = useRef(false);
  const menuStyle = useAnchoredPopover(open, trigger, menu, MENU_PLACEMENT);
  useSubmenuFocus(menu, submenu, listLoading(submenu, { mcp, ssh }));

  useEffect(() => {
    if (!open) {
      wasSubmenu.current = null;
      return;
    }
    if (wasSubmenu.current && !submenu) {
      (wasSubmenu.current === 'ssh' ? sshTrigger : mcpTrigger).current?.focus();
    } else if (!submenu) {
      const items = menu.current?.querySelectorAll<HTMLElement>('[role="menuitem"]');
      items?.[openAtEnd.current ? items.length - 1 : 0]?.focus();
    }
    wasSubmenu.current = submenu;
  }, [open, submenu]);

  useEffect(() => {
    if (!open) return;
    function onPointerDown(event: PointerEvent) {
      const target = event.target as Node;
      if (menu.current?.contains(target) || trigger.current?.contains(target)) return;
      setOpen(false);
      setSubmenu(null);
    }
    document.addEventListener('pointerdown', onPointerDown);
    return () => document.removeEventListener('pointerdown', onPointerDown);
  }, [open]);

  function close(restoreFocus = true) {
    setOpen(false);
    setSubmenu(null);
    if (restoreFocus) trigger.current?.focus();
  }

  function moveFocus(key: string) {
    const items = Array.from(
      menu.current?.querySelectorAll<HTMLElement>('[role="menuitem"]') ?? [],
    );
    if (!items.length) return;
    const at = items.indexOf(document.activeElement as HTMLElement);
    const next =
      key === 'Home'
        ? 0
        : key === 'End'
          ? items.length - 1
          : (at + (key === 'ArrowDown' ? 1 : -1) + items.length) % items.length;
    items[next]?.focus();
  }

  function take(event: React.ChangeEvent<HTMLInputElement>) {
    const picked = Array.from(event.target.files ?? []);
    event.target.value = '';
    if (picked.length) onFiles?.(picked);
  }

  return (
    <>
      <Tooltip content={t('attach.open')} side={tooltipSide}>
        <button
          ref={trigger}
          type="button"
          disabled={disabled}
          aria-haspopup={submenu ? 'dialog' : 'menu'}
          aria-expanded={open}
          aria-controls={open ? id : undefined}
          aria-label={t('attach.open')}
          onClick={() => {
            if (open) close();
            else {
              openAtEnd.current = false;
              onOpen?.();
              setOpen(true);
            }
          }}
          onKeyDown={(event) => {
            if (event.key !== 'ArrowDown' && event.key !== 'ArrowUp') return;
            event.preventDefault();
            openAtEnd.current = event.key === 'ArrowUp';
            if (!open) onOpen?.();
            setOpen(true);
          }}
          className={`ui-focus-ring inline-flex shrink-0 items-center justify-center transition-colors disabled:cursor-not-allowed disabled:opacity-50 ${iconButtonSize(toolbar)} ${iconButtonTone(open, toolbar)}`}
        >
          <PlusIcon toolbar={toolbar} />
        </button>
      </Tooltip>
      {onFiles ? (
        <input
          ref={filePicker}
          type="file"
          multiple
          hidden
          aria-hidden="true"
          tabIndex={-1}
          onChange={take}
        />
      ) : null}
      {open ? (
        <div
          ref={menu}
          id={id}
          role={submenu ? 'dialog' : 'menu'}
          aria-label={t(
            submenu === 'ssh' ? 'attach.ssh' : submenu === 'mcp' ? 'attach.mcp' : 'attach.open',
          )}
          className={COMPOSER_POPOVER_SURFACE}
          style={menuStyle}
          onBlur={(event) => {
            if (
              event.relatedTarget &&
              !event.currentTarget.contains(event.relatedTarget as Node) &&
              !trigger.current?.contains(event.relatedTarget as Node)
            )
              close(false);
          }}
          onKeyDown={(event) => {
            if (event.nativeEvent.isComposing || event.nativeEvent.keyCode === 229) return;
            if (event.key === 'Escape') {
              event.preventDefault();
              event.stopPropagation();
              if (submenu) setSubmenu(null);
              else close();
            } else if (!submenu && ['ArrowDown', 'ArrowUp', 'Home', 'End'].includes(event.key)) {
              event.preventDefault();
              moveFocus(event.key);
            }
          }}
        >
          {submenu === 'ssh' && ssh ? (
            <>
              <button type="button" className={COMPOSER_MENU_ROW} onClick={() => setSubmenu(null)}>
                <span className="rotate-180">
                  <ChevronIcon />
                </span>
                {t('attach.back')}
                <span className={COMPOSER_MENU_DETAIL}>{t('attach.ssh')}</span>
              </button>
              <SshSubmenu
                embedded
                choices={ssh.choices}
                loading={ssh.loading}
                saving={ssh.saving}
                error={ssh.error}
                onRetry={ssh.reload}
                onToggle={(choice, on) => ssh.toggle(choice.id, on)}
              />
            </>
          ) : submenu === 'mcp' && mcp ? (
            <>
              <button type="button" className={COMPOSER_MENU_ROW} onClick={() => setSubmenu(null)}>
                <span className="rotate-180">
                  <ChevronIcon />
                </span>
                {t('attach.back')}
                <span className={COMPOSER_MENU_DETAIL}>{t('attach.mcp')}</span>
              </button>
              <McpSubmenu
                embedded
                choices={mcp.choices}
                loading={mcp.loading}
                error={mcp.error}
                onRetry={mcp.reload}
                onToggle={(choice, on) => mcp.toggle(choice.connection, on)}
                onPermissions={afterClosing(onMcpPermissions, () => close(false))}
              />
            </>
          ) : (
            <>
              <div role="group" aria-label={t('attach.add')}>
                <p className={GROUP_HEADING}>{t('attach.add')}</p>
                {onFiles ? (
                  <button
                    type="button"
                    role="menuitem"
                    tabIndex={-1}
                    aria-label={t('attach.upload')}
                    className={COMPOSER_MENU_ROW}
                    onClick={() => {
                      close(false);
                      filePicker.current?.click();
                    }}
                  >
                    <PaperclipIcon />
                    <span className="shrink-0">{t('attach.file')}</span>
                  </button>
                ) : null}
                <button
                  type="button"
                  role="menuitem"
                  tabIndex={-1}
                  className={COMPOSER_MENU_ROW}
                  onClick={() => {
                    close(false);
                    onOpenGoal();
                  }}
                >
                  <GoalIcon />
                  <span className="shrink-0">{t('attach.goal')}</span>
                  <span title={goalSummary} className={COMPOSER_MENU_DETAIL}>
                    {goalSummary}
                  </span>
                </button>
              </div>
              <div role="group" aria-label={t('attach.tools')}>
                <p className={GROUP_HEADING}>{t('attach.tools')}</p>
                <button
                  type="button"
                  role="menuitem"
                  tabIndex={-1}
                  className={COMPOSER_MENU_ROW}
                  onClick={() => {
                    close(false);
                    onOpenSkills();
                  }}
                >
                  <SkillIcon className="h-[17px] w-[17px] shrink-0" />
                  <span className="shrink-0">{t('attach.skills')}</span>
                  <span className={COMPOSER_MENU_DETAIL}>{skillSummary}</span>
                  <ChevronIcon />
                </button>
                {mcp ? (
                  <button
                    ref={mcpTrigger}
                    type="button"
                    role="menuitem"
                    tabIndex={-1}
                    aria-haspopup="dialog"
                    aria-disabled={mcpBlockedReason ? true : undefined}
                    className={mcpRowClass(Boolean(mcpBlockedReason))}
                    onClick={() => {
                      if (!mcpBlockedReason) setSubmenu('mcp');
                    }}
                  >
                    <McpIcon />
                    <span className="shrink-0">{t('attach.mcp')}</span>
                    <span className={COMPOSER_MENU_DETAIL} title={mcpBlockedReason}>
                      {mcpBlockedReason ?? (mcp.count ? mcp.count : '')}
                    </span>
                    {mcpBlockedReason ? null : <ChevronIcon />}
                  </button>
                ) : null}
                {ssh ? (
                  <button
                    ref={sshTrigger}
                    type="button"
                    role="menuitem"
                    tabIndex={-1}
                    aria-haspopup="dialog"
                    className={COMPOSER_MENU_ROW}
                    onClick={() => {
                      ssh.reload();
                      setSubmenu('ssh');
                    }}
                  >
                    <SshIcon />
                    <span className="shrink-0">{t('attach.ssh')}</span>
                    <span className={COMPOSER_MENU_DETAIL}>{ssh.count ? ssh.count : ''}</span>
                    <ChevronIcon />
                  </button>
                ) : null}
                {onOpenPlugins ? (
                  <button
                    type="button"
                    role="menuitem"
                    tabIndex={-1}
                    aria-haspopup="dialog"
                    className={COMPOSER_MENU_ROW}
                    onClick={() => {
                      close();
                      onOpenPlugins();
                    }}
                  >
                    <PluginIcon />
                    <span className="shrink-0">{t('plugins.title')}</span>
                    <span className={COMPOSER_MENU_DETAIL}>{pluginSummary}</span>
                    <ChevronIcon />
                  </button>
                ) : null}
              </div>
              {onOpenEnvironment ? (
                <div role="group" aria-label={t('attach.workspace')}>
                  <p className={GROUP_HEADING}>{t('attach.workspace')}</p>
                  <button
                    type="button"
                    role="menuitem"
                    tabIndex={-1}
                    aria-haspopup="dialog"
                    className={COMPOSER_MENU_ROW}
                    onClick={() => {
                      close();
                      onOpenEnvironment();
                    }}
                  >
                    <EnvironmentIcon />
                    <span className="shrink-0">{t('environment.title')}</span>
                    <span className={COMPOSER_MENU_DETAIL} title={environmentSummary}>
                      {environmentSummary}
                    </span>
                    <ChevronIcon />
                  </button>
                </div>
              ) : null}
            </>
          )}
        </div>
      ) : null}
    </>
  );
}
