'use client';

import {
  useEffect,
  useId,
  useRef,
  useState,
  type ButtonHTMLAttributes,
  type ReactNode,
  type RefObject,
} from 'react';
import { useT } from '@/components/providers';
import { SkillIcon } from '../skills/SkillDialog';
import { GoalIcon } from '../goal/GoalIcon';
import { McpSubmenu } from '../mcp/McpSubmenu';
import { SshSubmenu } from '../ssh/SshSubmenu';
import type { ComposerSsh } from '../ssh/useComposerSsh';
import type { McpChoice } from '../mcp/useComposerMcp';
import { useAnchoredPopover } from '@/components/ui/anchoredPopover';
import { useComposerPlacement } from './composerFrame';
import { MENU_HEADING, MENU_ROW, menuRowClass } from '@/components/ui/menuStyles';
import { Tooltip, type TooltipSide } from '@/components/ui/Tooltip';
import {
  COMPOSER_POPOVER_SURFACE,
  COMPOSER_MENU_DETAIL,
  iconButtonSize,
  iconButtonTone,
} from './composerMenuStyles';
import { useSubmenuFocus } from './useSubmenuFocus';

/** The menu's width, and where it starts to scroll. */
const MENU_PLACEMENT = { width: 280, maxHeight: 480 } as const;

/** A group's label, with less padding so the whole menu fits above New task's box on a laptop. */
const GROUP_HEADING = `${MENU_HEADING} !pb-0.5 !pt-1`;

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

/** A row's 17px line icon. */
function RowIcon({ children }: { children: ReactNode }) {
  return (
    <svg
      viewBox="0 0 24 24"
      fill="none"
      stroke="currentColor"
      strokeWidth={1.6}
      strokeLinecap="round"
      strokeLinejoin="round"
      aria-hidden="true"
      className="h-[17px] w-[17px] shrink-0"
    >
      {children}
    </svg>
  );
}

const MCP_ICON = (
  <RowIcon>
    <path d="M9 3v4m6-4v4M5 7h14v5a7 7 0 0 1-14 0V7Zm7 12v2" />
  </RowIcon>
);
const PLUGIN_ICON = (
  <RowIcon>
    <path d="M3 3h7v7H3zM14 3h7v7h-7zM3 14h7v7H3zM17.5 14v7M14 17.5h7" />
  </RowIcon>
);
const SSH_ICON = (
  <RowIcon>
    <rect x="3" y="4" width="18" height="7" rx="2" />
    <rect x="3" y="13" width="18" height="7" rx="2" />
    <path d="M7 7.5h.01M7 16.5h.01" />
  </RowIcon>
);
const ENVIRONMENT_ICON = (
  <RowIcon>
    <rect x="3" y="5" width="18" height="14" rx="3" />
    <path d="m7 9 3 3-3 3m6 0h4" />
  </RowIcon>
);
const FILE_ICON = (
  <RowIcon>
    <path d="M21.4 11.1 12.3 20a5.5 5.5 0 0 1-7.8-7.8l9.2-9.1a3.7 3.7 0 0 1 5.2 5.2l-9.2 9.1a1.8 1.8 0 0 1-2.6-2.6l8.5-8.4" />
  </RowIcon>
);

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

function MenuRow({
  icon,
  label,
  detail,
  detailTitle,
  chevron = true,
  buttonRef,
  ...button
}: {
  icon: ReactNode;
  label: string;
  detail?: ReactNode;
  detailTitle?: string;
  chevron?: boolean;
  buttonRef?: RefObject<HTMLButtonElement>;
} & ButtonHTMLAttributes<HTMLButtonElement>) {
  return (
    <button
      ref={buttonRef}
      type="button"
      role="menuitem"
      tabIndex={-1}
      className={MENU_ROW}
      {...button}
    >
      {icon}
      <span className="shrink-0">{label}</span>
      {detail === undefined ? null : (
        <span className={COMPOSER_MENU_DETAIL} title={detailTitle}>
          {detail}
        </span>
      )}
      {chevron ? <ChevronIcon /> : null}
    </button>
  );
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
  onFiles: (files: File[]) => void;
  onOpenSkills: () => void;
  /** The number selected, or a note while defaults load. */
  skillSummary: string;
  goalSummary: string;
  onOpenGoal: () => void;
  mcp: {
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
  /** Absent hides the row. */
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
  const menuStyle = useAnchoredPopover(open, trigger, menu, useComposerPlacement(MENU_PLACEMENT));
  useSubmenuFocus(menu, submenu, Boolean(submenu && { mcp, ssh }[submenu]?.loading));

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
    if (picked.length) onFiles(picked);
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
      <input
        ref={filePicker}
        type="file"
        multiple
        hidden
        aria-hidden="true"
        tabIndex={-1}
        onChange={take}
      />
      {open ? (
        <div
          ref={menu}
          id={id}
          role={submenu ? 'dialog' : 'menu'}
          aria-label={t(submenu ? `attach.${submenu}` : 'attach.open')}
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
          {submenu ? (
            <>
              <button type="button" className={MENU_ROW} onClick={() => setSubmenu(null)}>
                <span className="rotate-180">
                  <ChevronIcon />
                </span>
                {t('attach.back')}
                <span className={COMPOSER_MENU_DETAIL}>{t(`attach.${submenu}`)}</span>
              </button>
              {submenu === 'ssh' && ssh ? (
                <SshSubmenu
                  choices={ssh.choices}
                  loading={ssh.loading}
                  saving={ssh.saving}
                  error={ssh.error}
                  onRetry={ssh.reload}
                  onToggle={(choice, on) => ssh.toggle(choice.id, on)}
                />
              ) : (
                <McpSubmenu
                  choices={mcp.choices}
                  loading={mcp.loading}
                  error={mcp.error}
                  onRetry={mcp.reload}
                  onToggle={(choice, on) => mcp.toggle(choice.connection, on)}
                  onPermissions={
                    onMcpPermissions &&
                    (() => {
                      close(false);
                      onMcpPermissions();
                    })
                  }
                />
              )}
            </>
          ) : (
            <>
              <div role="group" aria-label={t('attach.add')}>
                <p className={GROUP_HEADING}>{t('attach.add')}</p>
                <MenuRow
                  icon={FILE_ICON}
                  label={t('attach.file')}
                  aria-label={t('attach.upload')}
                  chevron={false}
                  onClick={() => {
                    close(false);
                    filePicker.current?.click();
                  }}
                />
                <MenuRow
                  icon={<GoalIcon />}
                  label={t('attach.goal')}
                  detail={goalSummary}
                  detailTitle={goalSummary}
                  chevron={false}
                  onClick={() => {
                    close(false);
                    onOpenGoal();
                  }}
                />
              </div>
              <div role="group" aria-label={t('attach.tools')}>
                <p className={GROUP_HEADING}>{t('attach.tools')}</p>
                <MenuRow
                  icon={<SkillIcon className="h-[17px] w-[17px] shrink-0" />}
                  label={t('attach.skills')}
                  detail={skillSummary}
                  onClick={() => {
                    close(false);
                    onOpenSkills();
                  }}
                />
                <MenuRow
                  icon={MCP_ICON}
                  label={t('attach.mcp')}
                  detail={mcpBlockedReason ?? (mcp.count || '')}
                  detailTitle={mcpBlockedReason}
                  chevron={!mcpBlockedReason}
                  buttonRef={mcpTrigger}
                  aria-haspopup="dialog"
                  aria-disabled={mcpBlockedReason ? true : undefined}
                  className={mcpBlockedReason ? menuRowClass({ disabled: true }) : MENU_ROW}
                  onClick={() => {
                    if (!mcpBlockedReason) setSubmenu('mcp');
                  }}
                />
                {ssh ? (
                  <MenuRow
                    icon={SSH_ICON}
                    label={t('attach.ssh')}
                    detail={ssh.count || ''}
                    buttonRef={sshTrigger}
                    aria-haspopup="dialog"
                    onClick={() => {
                      ssh.reload();
                      setSubmenu('ssh');
                    }}
                  />
                ) : null}
                {onOpenPlugins ? (
                  <MenuRow
                    icon={PLUGIN_ICON}
                    label={t('plugins.title')}
                    detail={pluginSummary ?? ''}
                    aria-haspopup="dialog"
                    onClick={() => {
                      close();
                      onOpenPlugins();
                    }}
                  />
                ) : null}
              </div>
              {onOpenEnvironment ? (
                <div role="group" aria-label={t('attach.workspace')}>
                  <p className={GROUP_HEADING}>{t('attach.workspace')}</p>
                  <MenuRow
                    icon={ENVIRONMENT_ICON}
                    label={t('environment.title')}
                    detail={environmentSummary ?? ''}
                    detailTitle={environmentSummary}
                    aria-haspopup="dialog"
                    onClick={() => {
                      close();
                      onOpenEnvironment();
                    }}
                  />
                </div>
              ) : null}
            </>
          )}
        </div>
      ) : null}
    </>
  );
}
