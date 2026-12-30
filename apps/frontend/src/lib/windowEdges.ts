// The edges of what a reader sees: what a phone's camera, corners and home bar cover, and what a
// touch keyboard leaves of the window. `design/tokens/edges.css` has both as properties, for
// the layers that fill the window.

/** Less is a rounding or a bar of the browser, not a keyboard. */
const LEAST_KEYBOARD_PX = 40;

/** How far in from an edge of the screen something may be covered. */
export function safeInset(edge: 'top' | 'right' | 'bottom' | 'left'): number {
  const value = getComputedStyle(document.documentElement).getPropertyValue(`--ui-safe-${edge}`);
  return Number.parseFloat(value) || 0;
}

/**
 * Keeps the layers that fill the window above a touch keyboard. Where the keyboard makes the window
 * itself smaller (`interactiveWidget` in app/layout.tsx) there is nothing to do. A Safari before
 * 27.3 lays it over the window, and moves the view down to the field.
 */
export function followTouchKeyboard(): () => void {
  const view = window.visualViewport;
  if (!view) return () => {};
  const root = document.documentElement;
  let up = false;
  const follow = () => {
    // A pinch makes the view smaller too.
    const hidden = view.scale > 1.01 ? 0 : root.clientHeight - view.height;
    const was = up;
    up = hidden > LEAST_KEYBOARD_PX;
    const top = up ? Math.min(hidden, Math.max(0, view.offsetTop)) : 0;
    root.style.setProperty('--ui-view-top', `${top}px`);
    root.style.setProperty('--ui-view-bottom', `${up ? hidden - top : 0}px`);
    // The keyboard covers the home bar.
    if (up) root.style.setProperty('--ui-safe-bottom', '0px');
    else root.style.removeProperty('--ui-safe-bottom');
    // The browser brought the field into the view it had before the layers gave way.
    if (up && !was) document.activeElement?.scrollIntoView({ block: 'nearest' });
  };
  follow();
  view.addEventListener('resize', follow);
  view.addEventListener('scroll', follow);
  return () => {
    view.removeEventListener('resize', follow);
    view.removeEventListener('scroll', follow);
  };
}
