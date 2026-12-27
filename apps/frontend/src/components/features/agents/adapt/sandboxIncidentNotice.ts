const TOO_LARGE =
  'The environment is too large for a copy to be kept. If its server shuts down, its files are lost.';

const LINES: Record<string, (alias: string, crashed: boolean) => string> = {
  out_of_memory: () => 'The environment ran out of memory, and some processes were stopped.',
  container_exited: () =>
    'The environment stopped unexpectedly. It starts again with your next message.',
  mcp_server_failed: (alias, crashed) =>
    crashed
      ? `${alias} stopped unexpectedly. It starts again when it is next used.`
      : `${alias} could not start, so its tools were not available.`,
  archive_too_large: () => TOO_LARGE,
  checkpoint_too_large: () => TOO_LARGE,
  checkpoint_no_space: () =>
    'Its server had no room to keep a copy of the environment. If the server shuts down, its files are lost.',
};

/**
 * The line for a `sandbox_incident` event ("Sandbox incidents" in docs/developer/operations.md);
 * an unknown kind reads generically.
 */
export function sandboxIncidentMessage(payload: Record<string, unknown>): string {
  const kind = typeof payload.incident === 'string' ? payload.incident : '';
  const alias =
    typeof payload.alias === 'string' && payload.alias ? payload.alias : 'A tool server';
  const line = Object.hasOwn(LINES, kind) ? LINES[kind] : undefined;
  return line
    ? line(alias, payload.server_phase === 'crashed')
    : 'Something went wrong in the environment.';
}
