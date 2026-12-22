import {
  MENU_ACTIONS,
  MENU_COMPOSER,
  MENU_HEADING,
  MENU_POSITIONED,
  MENU_ROW,
} from '@/components/ui/menuStyles';

/** Shared presentation for the slash-command suggestions and new-models list. */
export const COMPOSER_MENU_SURFACE = `${MENU_COMPOSER} overflow-y-auto p-2`;

/** The add menu: a popover on its own button, placed by `useAnchoredPopover`. */
export const COMPOSER_POPOVER_SURFACE = `${MENU_POSITIONED} ${MENU_ACTIONS}`;

/**
 * A control in the new task's toolbar: 36px tall, with the 8px corners that
 * are concentric with the box's 16px ones, 8px in. Borderless at rest.
 */
export const TOOLBAR_CONTROL = 'min-h-9 gap-[7px] rounded-md px-2.5 py-1 text-[13.5px]';

/**
 * An icon-only composer control's size: at the toolbar's height in the new
 * task's toolbar, and smaller beside a follow-up.
 */
export function iconButtonSize(toolbar?: boolean): string {
  const size = toolbar ? 'h-9 w-9' : 'h-7 w-7';
  return `${size} rounded-md [@media(pointer:coarse)]:h-11 [@media(pointer:coarse)]:w-11`;
}

/**
 * An icon-only composer control's ink. In the new task's toolbar it is a step
 * under the labels beside it, not the muted ink of a hint.
 */
export function iconButtonTone(open: boolean, toolbar?: boolean): string {
  if (open) return 'bg-surface-hover text-foreground';
  const rest = toolbar ? 'text-foreground/80' : 'text-muted';
  return `${rest} hover:bg-surface-hover hover:text-foreground`;
}

export const COMPOSER_MENU_HEADING = MENU_HEADING;

export const COMPOSER_MENU_ROW = MENU_ROW;

export const COMPOSER_MENU_DETAIL =
  'ml-auto min-w-0 truncate text-right text-xs font-normal text-secondary';
