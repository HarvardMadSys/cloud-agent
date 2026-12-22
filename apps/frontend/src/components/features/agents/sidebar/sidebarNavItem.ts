/**
 * A row of the navigation that takes the task list's place: My settings' pages
 * and the admin sections. The current one is a raised card, and holds the task
 * list's crimson bar (`ActiveRowBar`), which slides between rows as it does there.
 */
export function sidebarNavItem(current: boolean): string {
  return `ui-focus-ring flex min-h-9 items-center gap-2.5 rounded-md px-2 py-1 text-[13.5px] leading-5 transition-colors [@media(pointer:coarse)]:min-h-11 ${
    current
      ? 'relative bg-surface-raised font-medium text-foreground shadow-xs ring-1 ring-inset ring-border'
      : 'text-secondary hover:bg-surface-hover hover:text-foreground'
  }`;
}
