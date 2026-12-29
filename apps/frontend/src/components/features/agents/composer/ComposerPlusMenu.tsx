'use client';

import {
  useId,
  useRef,
  useState,
  type ButtonHTMLAttributes,
  type ComponentProps,
  type ReactNode,
  type RefObject,
} from 'react';
import { useT } from '@/components/providers';
import { SkillIcon } from '../skills/SkillDialog';
import { GoalIcon } from '../goal/GoalIcon';
import type { ComposerSsh } from '../ssh/useComposerSsh';
import type { McpChoice } from '../mcp/useComposerMcp';
import { useComposerPlacement } from './composerFrame';
import { McpSubmenu, SshSubmenu, usePopupPart } from './popupParts';
import { MENU_HEADING, MENU_ROW, menuRowClass } from '@/components/ui/menuStyles';
import { Tooltip, type TooltipSide } from '@/components/ui/Tooltip';
import { usePopupMenu } from '@/components/ui/usePopupMenu';
import { ForwardIcon, PlusIcon } from '@/components/ui/icons';
import { MCP_LOGO } from '@/components/ui/mcpLogo';
import {
  COMPOSER_POPOVER_SURFACE,
  COMPOSER_MENU_DETAIL,
  iconButtonSize,
  iconButtonTone,
} from './composerMenuStyles';
import { useSubmenuFocus, useSubmenuReturn } from './useSubmenuFocus';

/** The menu's width, and where it starts to scroll. */
const MENU_PLACEMENT = { width: 280, maxHeight: 480 } as const;

/** A group's label, with less padding so the whole menu fits above New task's box on a laptop. */
const GROUP_HEADING = `${MENU_HEADING} !pb-0.5 !pt-1`;

/** A row's 16px line icon. */
export function RowIcon({ children }: { children: ReactNode }) {
  return (
    <svg
      viewBox="0 0 24 24"
      fill="none"
      stroke="currentColor"
      strokeWidth={1.8}
      strokeLinecap="round"
      strokeLinejoin="round"
      aria-hidden="true"
      className="h-4 w-4 shrink-0"
    >
      {children}
    </svg>
  );
}

export const MCP_ICON = (
  <RowIcon>
    <path {...MCP_LOGO} />
  </RowIcon>
);
const PLUGIN_ICON = (
  <RowIcon>
    <path d="M3 3h7v7H3zM14 3h7v7h-7zM3 14h7v7H3zM17.5 14v7M14 17.5h7" />
  </RowIcon>
);
export const SSH_ICON = (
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
export const FILE_ICON = (
  <RowIcon>
    <path d="M21.4 11.1 12.3 20a5.5 5.5 0 0 1-7.8-7.8l9.2-9.1a3.7 3.7 0 0 1 5.2 5.2l-9.2 9.1a1.8 1.8 0 0 1-2.6-2.6l8.5-8.4" />
  </RowIcon>
);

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
      {chevron ? <ForwardIcon size={14} className="text-muted" /> : null}
    </button>
  );
}

/**
 * The open submenu: whether it waits for its code or for its list. While its code is not there,
 * `description` is `waitingId`, the id of the words that say so.
 */
function useSubmenuArrival(
  waitingId: string,
  submenu: 'mcp' | 'ssh' | null,
  lists: Record<'mcp' | 'ssh', { loading: boolean } | undefined>,
) {
  const parts = { mcp: usePopupPart(McpSubmenu), ssh: usePopupPart(SshSubmenu) };
  const arrived = submenu === null || parts[submenu];
  return {
    description: arrived ? undefined : waitingId,
    loads: !arrived || Boolean(submenu && lists[submenu]?.loading),
  };
}

/** The hidden field that opens the browser's file picker, and what opens it. */
export function useFilePicker(onFiles: (files: File[]) => void) {
  const field = useRef<HTMLInputElement>(null);
  return {
    pick: () => field.current?.click(),
    input: (
      <input
        ref={field}
        type="file"
        multiple
        hidden
        aria-hidden="true"
        tabIndex={-1}
        onChange={(event) => {
          const picked = Array.from(event.target.files ?? []);
          event.target.value = '';
          if (picked.length) onFiles(picked);
        }}
      />
    ),
  };
}

export function PlusButton({
  open,
  tooltipSide,
  toolbar,
  ...button
}: ComponentProps<'button'> & {
  open: boolean;
  /** Where the button's tooltip goes when it fits: away from the controls beside it. */
  tooltipSide?: TooltipSide;
  /** In the new task's toolbar, at its controls' height. */
  toolbar?: boolean;
}) {
  const t = useT();
  return (
    <Tooltip content={t('attach.open')} side={tooltipSide}>
      <button
        type="button"
        aria-expanded={open}
        aria-label={t('attach.open')}
        {...button}
        className={`ui-focus-ring ui-press inline-flex shrink-0 items-center justify-center disabled:cursor-not-allowed disabled:opacity-50 ${iconButtonSize(toolbar)} ${iconButtonTone(open, toolbar)}`}
      >
        <PlusIcon />
      </button>
    </Tooltip>
  );
}

/** What the + menu offers for the message. */
export interface PlusMenuProps {
  onFiles: (files: File[]) => void;
  onOpenSkills: () => void;
  /** The number selected, or a note while defaults load. */
  skillSummary: string;
  goalSummary: string;
  /** Absent for an agent that takes no goal: the row is not shown. */
  onOpenGoal?: () => void;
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
}: PlusMenuProps & {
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
  const files = useFilePicker(onFiles);

  function changeOpen(next: boolean) {
    if (next) onOpen?.();
    else setSubmenu(null);
    setOpen(next);
  }
  const popup = usePopupMenu({
    open,
    onOpenChange: changeOpen,
    triggerRef: trigger,
    menuRef: menu,
    placement: useComposerPlacement(MENU_PLACEMENT),
  });
  useSubmenuReturn(submenu, { mcp: mcpTrigger, ssh: sshTrigger }, () => setSubmenu(null));
  const waitingId = `${id}-waiting`;
  const { description, loads } = useSubmenuArrival(waitingId, submenu, { mcp, ssh });
  useSubmenuFocus(menu, submenu, loads);

  /** A submenu holds fields and switches, which a menu may not. */
  const role = submenu ? 'dialog' : 'menu';

  function close(restoreFocus = true) {
    changeOpen(false);
    if (restoreFocus) trigger.current?.focus();
  }

  function closeThen(act?: () => void) {
    return (
      act &&
      (() => {
        close(false);
        act();
      })
    );
  }

  return (
    <>
      <PlusButton
        ref={trigger}
        {...{ open, disabled, tooltipSide, toolbar }}
        aria-haspopup={role}
        aria-controls={open ? id : undefined}
        onClick={() => (open ? close() : changeOpen(true))}
        onKeyDown={popup.triggerKeyDown}
      />
      {files.input}
      {open ? (
        <div
          ref={menu}
          id={id}
          role={role}
          aria-label={t(submenu ? `attach.${submenu}` : 'attach.open')}
          aria-describedby={description}
          className={COMPOSER_POPOVER_SURFACE}
          style={popup.style}
          onKeyDown={submenu ? undefined : popup.onKeyDown}
        >
          {submenu ? (
            <>
              <button type="button" className={MENU_ROW} onClick={() => setSubmenu(null)}>
                <span className="rotate-180">
                  <ForwardIcon size={14} className="text-muted" />
                </span>
                {t('attach.back')}
                <span className={COMPOSER_MENU_DETAIL}>{t(`attach.${submenu}`)}</span>
              </button>
              {submenu === 'ssh' && ssh ? (
                <SshSubmenu
                  waitingId={waitingId}
                  choices={ssh.choices}
                  loading={ssh.loading}
                  saving={ssh.saving}
                  error={ssh.error}
                  onRetry={ssh.reload}
                  onToggle={(choice, on) => ssh.toggle(choice.id, on)}
                />
              ) : (
                <McpSubmenu
                  waitingId={waitingId}
                  choices={mcp.choices}
                  loading={mcp.loading}
                  error={mcp.error}
                  onRetry={mcp.reload}
                  onToggle={(choice, on) => mcp.toggle(choice.connection, on)}
                  onPermissions={closeThen(onMcpPermissions)}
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
                  onClick={closeThen(() => files.pick())}
                />
                {onOpenGoal && (
                  <MenuRow
                    icon={<GoalIcon />}
                    label={t('attach.goal')}
                    detail={goalSummary}
                    detailTitle={goalSummary}
                    chevron={false}
                    onClick={closeThen(onOpenGoal)}
                  />
                )}
              </div>
              <div role="group" aria-label={t('attach.tools')}>
                <p className={GROUP_HEADING}>{t('attach.tools')}</p>
                <MenuRow
                  icon={<SkillIcon className="h-4 w-4 shrink-0" />}
                  label={t('attach.skills')}
                  detail={skillSummary}
                  onClick={closeThen(onOpenSkills)}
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
