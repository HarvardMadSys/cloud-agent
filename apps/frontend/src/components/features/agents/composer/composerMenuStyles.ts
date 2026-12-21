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

export const COMPOSER_MENU_HEADING = MENU_HEADING;

export const COMPOSER_MENU_ROW = MENU_ROW;

export const COMPOSER_MENU_DETAIL =
  'ml-auto min-w-0 truncate text-right text-xs font-normal text-muted';
