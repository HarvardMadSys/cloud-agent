import { MENU_ACTIONS, MENU_COMPOSER, MENU_POSITIONED } from '@/components/ui/menuStyles';
import { SCROLL_AREA } from '@/components/ui/ScrollArea';

export const COMPOSER_MENU_SURFACE = `${MENU_COMPOSER} ${SCROLL_AREA} p-2`;

export const COMPOSER_POPOVER_SURFACE = `${MENU_POSITIONED} ${MENU_ACTIONS}`;

/**
 * A control in the new task's toolbar: 36px tall, its 8px corners concentric with the box's 16px
 * ones.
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

export function iconButtonTone(open: boolean, toolbar?: boolean): string {
  if (open) return 'bg-surface-hover text-foreground';
  const rest = toolbar ? 'text-foreground/80' : 'text-muted';
  return `${rest} hover:bg-surface-hover hover:text-foreground`;
}

export const COMPOSER_MENU_DETAIL =
  'ml-auto min-w-0 truncate text-right text-xs font-normal text-secondary';
