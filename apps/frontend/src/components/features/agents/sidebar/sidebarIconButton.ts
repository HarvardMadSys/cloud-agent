/**
 * The sidebar's icon buttons: 32 px to hit, with the hover painted in the 28 px inside (`bg-clip-
 * content`); 44 px on a touch screen. `ui-press` also eases the opacity of one that shows on hover.
 */
const ICON_BUTTON =
  'ui-focus-ring ui-press inline-flex h-8 w-8 shrink-0 items-center justify-center rounded-md bg-clip-content p-0.5 text-muted ready:hover:text-foreground [@media(pointer:coarse)]:h-11 [@media(pointer:coarse)]:w-11';

export const SIDEBAR_ICON_BUTTON = `${ICON_BUTTON} ready:hover:bg-surface-hover`;

/** The same button on a row, whose own hover tint is under it: its hover is one step past that. */
export const SIDEBAR_ROW_ICON_BUTTON = `${ICON_BUTTON} ready:hover:bg-border`;
