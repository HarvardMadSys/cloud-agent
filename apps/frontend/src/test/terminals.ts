import type { AgentTerminalApi, AgentTerminalListApi, OpenedAgentTerminal } from '@/lib/api/agents';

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

/** A running shell in the workspace, as the control plane lists it. */
export function terminal(id: string, shell = 'zsh'): AgentTerminalApi {
  return {
    id,
    shell,
    state: 'running',
    cwd: '/workspace',
    rows: 24,
    cols: 80,
    last_seq: 0,
  };
}

/**
 * What opening `opened` answers, for a test whose stream double never reads
 * the opened stream: one that no pane can take, so a pane attaches as to any
 * terminal.
 */
export function openedTerminal(opened: AgentTerminalApi): OpenedAgentTerminal {
  return { terminal: opened, stream: { take: () => null, release: () => {} } };
}
