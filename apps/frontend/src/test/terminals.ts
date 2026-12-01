import type { AgentTerminalApi, AgentTerminalListApi } from '@/lib/api/agents';

/** The most input one request may carry, as a sandbox manager advertises it by default. */
export const TERMINAL_INPUT_LIMIT = 65_536;

/**
 * A workspace's terminals as the control plane lists them, with the limits its
 * sandbox manager advertises (by default, four terminals and 64 KiB of input).
 * A test overrides what it exercises.
 */
export function terminalListing(
  terminals: AgentTerminalApi[] = [],
  limits: Partial<Omit<AgentTerminalListApi, 'terminals'>> = {},
): AgentTerminalListApi {
  return { terminals, max_sessions: 4, max_input_bytes: TERMINAL_INPUT_LIMIT, ...limits };
}
