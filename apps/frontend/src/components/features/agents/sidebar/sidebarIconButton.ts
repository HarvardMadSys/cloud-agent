/**
 * The sidebar's icon buttons: the task list's toggle, Search, View options,
 * New project, a project's New task and a row's More. Each is one size: a
 * 32 px square that the pointer hits, which paints its hover in the 28 px
 * inside it (`bg-clip-content`). They were 24, 28, 32 and 36 px. On a touch
 * screen each is 44 px.
 */
export const SIDEBAR_ICON_BUTTON =
  'ui-focus-ring inline-flex h-8 w-8 shrink-0 items-center justify-center rounded-md bg-clip-content p-0.5 text-muted transition-colors hover:bg-surface-hover hover:text-foreground [@media(pointer:coarse)]:h-11 [@media(pointer:coarse)]:w-11';
