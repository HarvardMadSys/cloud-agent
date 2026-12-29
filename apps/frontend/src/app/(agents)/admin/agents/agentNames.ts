/** In the order the console lists them. */
const AGENT_NAMES: Record<string, string> = {
  'claude-code': 'Claude Code',
  codex: 'Codex',
  pi: 'pi',
  opencode: 'OpenCode',
  kilo: 'Kilo Code',
  grok: 'Grok Build',
  muse: 'Muse Code',
  antigravity: 'Antigravity',
};

export const KNOWN_AGENTS = Object.keys(AGENT_NAMES);

export function agentName(runtime: string): string {
  return AGENT_NAMES[runtime] ?? runtime;
}

/** The known agents in their order, then any other by name. */
export function compareAgents(first: string, second: string): number {
  const rank = (runtime: string) => {
    const at = KNOWN_AGENTS.indexOf(runtime);
    return at === -1 ? KNOWN_AGENTS.length : at;
  };
  return rank(first) - rank(second) || first.localeCompare(second);
}
