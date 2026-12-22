/**
 * One shared load of the xterm runtime (81 KB gzipped). The panel starts it when it becomes
 * visible, so that it does not sit on the click-to-prompt path, and the panes await the same
 * promise.
 */
type TerminalRuntime = [typeof import('@xterm/xterm'), typeof import('@xterm/addon-fit')];

let pending: Promise<TerminalRuntime> | null = null;

export function loadTerminalRuntime(): Promise<TerminalRuntime> {
  pending ??= Promise.all([import('@xterm/xterm'), import('@xterm/addon-fit')]).catch(
    (cause: unknown) => {
      // A transient chunk-download failure must not poison every later pane.
      pending = null;
      throw cause;
    },
  );
  return pending;
}
