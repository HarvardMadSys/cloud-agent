import type { AgentTerminalApi, AgentTerminalListApi, OpenedAgentTerminal } from '@/lib/api/agents';

export const TERMINAL_INPUT_LIMIT = 65_536;

export function terminalListing(
  terminals: AgentTerminalApi[] = [],
  limits: Partial<Omit<AgentTerminalListApi, 'terminals'>> = {},
): AgentTerminalListApi {
  return { terminals, max_sessions: 4, max_input_bytes: TERMINAL_INPUT_LIMIT, ...limits };
}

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

/** A stream that no pane can take, so that a pane attaches as to any terminal. */
export function openedTerminal(opened: AgentTerminalApi): OpenedAgentTerminal {
  return { terminal: opened, stream: { take: () => null, release: () => {} } };
}
