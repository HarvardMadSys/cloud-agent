/** How far a mouse may drift during a press that is still meant for one thing. */
const STILL_PX = 4;

/**
 * Gives a click in `root` to what was pressed although the page moved under the pointer. The
 * browser gives a click whose target went before the release to neither place, or for a finger to
 * what came. A reader who moves the mouse away or turns the wheel before letting go still opens
 * nothing.
 *
 * `pressedBy` says what a press is for: null leaves its click to the browser. Returns what ends it.
 */
export function holdPresses(
  root: HTMLElement,
  pressedBy: (event: PointerEvent) => Element | null,
): () => void {
  let pressed: { control: Element; x: number; y: number; drift: number } | null = null;
  const press = (event: PointerEvent) => {
    const control = event.button === 0 ? pressedBy(event) : null;
    // A finger that drifted too far for a tap has no click.
    const drift = event.pointerType === 'touch' ? Infinity : STILL_PX;
    pressed =
      control && root.contains(control)
        ? { control, x: event.clientX, y: event.clientY, drift }
        : null;
  };
  const forget = () => {
    pressed = null;
  };
  const click = (event: MouseEvent) => {
    const was = pressed;
    pressed = null;
    // A click from the keyboard (`detail` 0) has no press.
    if (!was?.control.isConnected || event.detail === 0) return;
    if (was.control.contains(event.target as Node)) return;
    if (Math.hypot(event.clientX - was.x, event.clientY - was.y) > was.drift) return;
    event.preventDefault();
    // Nothing else on `root` is told of the click that missed either.
    event.stopImmediatePropagation();
    was.control.dispatchEvent(new MouseEvent('click', event));
  };
  root.addEventListener('pointerdown', press, true);
  root.addEventListener('pointercancel', forget, true);
  root.addEventListener('wheel', forget, { passive: true });
  root.addEventListener('click', click, true);
  return () => {
    root.removeEventListener('pointerdown', press, true);
    root.removeEventListener('pointercancel', forget, true);
    root.removeEventListener('wheel', forget);
    root.removeEventListener('click', click, true);
  };
}
