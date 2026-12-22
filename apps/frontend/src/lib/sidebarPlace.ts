// Where a browser last left the task list: folded or not, and how wide.

/** `1` while the reader keeps the list folded. */
export const SIDEBAR_COLLAPSED_STORAGE_KEY = 'agents.sidebar.collapsed';
export const SIDEBAR_WIDTH_STORAGE_KEY = 'agents.sidebar.width';

/** The list's own limits, and the most of the window it may take. */
export const SIDEBAR_WIDTHS = {
  defaultWidth: 288,
  minWidth: 180,
  maxWidth: 520,
  maxViewportFraction: 0.4,
} as const;

/** The list's width where the server draws it, from `sidebarBootScript`. */
export const OPENING_SIDEBAR_WIDTH = `var(--agents-sidebar-width, ${SIDEBAR_WIDTHS.defaultWidth}px)`;

/**
 * Puts the stored place on `<html>` before first paint, for the task list the server drew without
 * knowing it (`OpeningShell`). The width is clamped as `useResizablePane` does. Self-contained and
 * never throws, as `themeBootScript`.
 */
export function sidebarBootScript(): string {
  const { minWidth, maxWidth, maxViewportFraction } = SIDEBAR_WIDTHS;
  return [
    '(function(){try{',
    'var s=localStorage,e=document.documentElement;',
    `if(s.getItem(${JSON.stringify(SIDEBAR_COLLAPSED_STORAGE_KEY)})==='1')e.setAttribute('data-sidebar','collapsed');`,
    `var w=Math.round(Number(s.getItem(${JSON.stringify(SIDEBAR_WIDTH_STORAGE_KEY)})));`,
    `var m=Math.max(${minWidth},Math.min(${maxWidth},Math.round(innerWidth*${maxViewportFraction})));`,
    `if(w>0)e.style.setProperty('--agents-sidebar-width',Math.min(Math.max(w,${minWidth}),m)+'px');`,
    '}catch(e){}})()',
  ].join('');
}
