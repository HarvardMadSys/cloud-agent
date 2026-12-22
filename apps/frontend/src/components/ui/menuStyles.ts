/** The shared look of every floating selection list and popup menu. */

export const MENU_SURFACE =
  'flex flex-col overflow-hidden rounded-xl border border-border bg-surface-raised text-foreground shadow-card';

/** A panel placed with `useAnchoredPopover`, which grows from its trigger as it arrives. */
export const MENU_POSITIONED = 'ui-pop fixed z-[100] m-0';

/** A panel holding only action rows, which scrolls as a whole. */
export const MENU_ACTIONS =
  'flex flex-col overflow-y-auto overscroll-contain rounded-xl border border-border bg-surface-raised p-1.5 text-foreground shadow-card';

/** A panel hanging off the composer, laid out by `useComposerMenuLayout`. */
export const MENU_COMPOSER =
  'flex flex-col overflow-hidden absolute bottom-[calc(100%+8px)] left-0 right-0 z-50 max-h-[min(28rem,60dvh)] rounded-xl border border-border bg-surface-raised text-foreground shadow-card';

export const MENU_SCROLL = 'min-h-0 flex-1 overflow-y-auto overscroll-contain p-1.5 outline-none';

export const MENU_HEADING = 'px-2.5 pb-1 pt-2 text-[12px] font-medium text-secondary';

export const MENU_LABEL = 'px-3.5 pb-1 pt-3 text-xs font-medium text-secondary';

export const MENU_DIVIDER = 'my-1 h-px shrink-0 bg-border';

export const MENU_FOOTER =
  'flex shrink-0 flex-wrap items-center gap-1 border-t border-border p-1.5';

export const MENU_SEARCH =
  'm-1.5 mb-1 flex shrink-0 items-center gap-2 rounded-lg border border-border bg-surface-muted px-2.5 focus-within:border-focus';

export const MENU_SEARCH_INPUT =
  'h-8 min-w-0 flex-1 bg-transparent text-base text-foreground outline-none placeholder:text-muted sm:text-[13px]';

export const MENU_EMPTY = 'px-2.5 py-5 text-center text-[13px] text-secondary';

export const MENU_EMPTY_START = 'px-2.5 py-5 text-left text-[13px] text-secondary';

const MENU_FOOTER_ACTION_BASE =
  'flex min-h-9 min-w-0 flex-1 items-center gap-2 rounded-lg px-2.5 py-1.5 text-left text-[13px] transition-colors hover:bg-surface-hover focus-visible:bg-surface-hover focus-visible:outline-none active:bg-border [@media(pointer:coarse)]:min-h-11';

export const MENU_FOOTER_ACTION = `${MENU_FOOTER_ACTION_BASE} text-foreground`;

export const MENU_FOOTER_ACTION_ACCENT = `${MENU_FOOTER_ACTION_BASE} text-accent`;

/**
 * `hover:`/`focus:` rather than `:enabled`, which would miss link rows; disabled and
 * `aria-disabled` rows opt back out.
 */
const SUPPRESS_HIGHLIGHT =
  'disabled:hover:bg-transparent disabled:focus:bg-transparent disabled:active:bg-transparent aria-disabled:hover:bg-transparent aria-disabled:focus:bg-transparent aria-disabled:active:bg-transparent disabled:cursor-not-allowed disabled:opacity-50 aria-disabled:cursor-not-allowed aria-disabled:opacity-50';

export function menuRowClass({
  selected = false,
  active = false,
  disabled = false,
  destructive = false,
  accent = false,
  align = 'center',
  interactive = true,
}: {
  selected?: boolean;
  active?: boolean;
  disabled?: boolean;
  destructive?: boolean;
  /** An ordinary row whose action carries emphasis, such as creating a repo. */
  accent?: boolean;
  /** `start` for a two-line row whose checkmark belongs beside the title. */
  align?: 'center' | 'start';
  /** False for a listbox option: focus stays in its combobox, so only `active` highlights it. */
  interactive?: boolean;
} = {}): string {
  const base = `flex min-h-9 w-full gap-2 rounded-lg px-2.5 py-1.5 text-left text-[13px] leading-5 transition-colors focus-visible:outline-none focus-visible:ring-2 focus-visible:ring-inset focus-visible:ring-focus [@media(pointer:coarse)]:min-h-11 ${
    align === 'start' ? 'items-start' : 'items-center'
  }`;
  if (disabled) return `${base} cursor-not-allowed text-muted opacity-50`;
  // A row is too wide to scale, so a press answers with the tint one step past its hover.
  const hover = interactive
    ? destructive
      ? 'hover:bg-status-error/10 focus:bg-status-error/10 active:bg-status-error/20 '
      : selected
        ? 'hover:bg-accent-subtle focus:bg-accent-subtle active:bg-accent/20 '
        : 'hover:bg-surface-hover focus:bg-surface-hover active:bg-border '
    : '';
  if (destructive) return `${base} cursor-pointer text-status-error ${hover}${SUPPRESS_HIGHLIGHT}`;
  // The highlight is the same tint on every row. A ring here would read as a
  // second focus beside the search field's; the ink and the check mark still
  // say which row is selected.
  if (selected)
    return `${base} cursor-pointer font-medium text-accent ${hover}${
      active ? 'bg-surface-hover' : 'bg-accent-subtle'
    } ${SUPPRESS_HIGHLIGHT}`;
  const tone = accent ? 'text-accent' : 'text-foreground';
  return `${base} cursor-pointer ${tone} ${hover}${
    active ? 'bg-surface-hover' : ''
  } ${SUPPRESS_HIGHLIGHT}`;
}

/** An option row for a listbox: only `active` paints the highlight. */
export function menuOptionClass(selected: boolean, active: boolean, disabled = false): string {
  return menuRowClass({ selected, active, disabled, interactive: false });
}

export const MENU_ROW_DESTRUCTIVE = menuRowClass({ destructive: true });

export const MENU_ROW = menuRowClass();

/** A non-interactive row, such as an MCP server with a switch. */
export const MENU_ROW_STATIC =
  'flex min-h-9 w-full items-center gap-2 rounded-lg px-2.5 py-1.5 text-left text-[13px] leading-5 text-foreground [@media(pointer:coarse)]:min-h-11';

export const MENU_ROW_SELECTED = menuRowClass({ selected: true });

/** A two-line row whose checkmark belongs beside its title. */
export const MENU_ROW_START = menuRowClass({ align: 'start' });

export const MENU_ROW_SELECTED_START = menuRowClass({ selected: true, align: 'start' });
