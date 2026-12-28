import type { ModelProtocol, ModelStatus } from '@/lib/api/modelConnections';
import type { TranslationKey, Translator } from '@/lib/i18n/translate';

const AGENT_NAMES: Readonly<Record<string, string>> = {
  antigravity: 'Antigravity',
  'claude-code': 'Claude Code',
  codex: 'Codex',
  grok: 'Grok Build',
  kilo: 'Kilo Code',
  muse: 'Muse Code',
  opencode: 'OpenCode',
  pi: 'pi',
};
export function connectionAgentName(runtime: string): string {
  return Object.hasOwn(AGENT_NAMES, runtime) ? AGENT_NAMES[runtime] : runtime;
}
export function connectionAgentNames(runtimes: readonly string[]): string {
  return runtimes.map(connectionAgentName).join(', ');
}
const REASONS: Readonly<Record<string, TranslationKey>> = {
  supported: 'connections.reason.supported',
  blocked_address: 'connections.reason.blocked_address',
  unreachable: 'connections.reason.unreachable',
  too_slow: 'connections.reason.too_slow',
  tls: 'connections.reason.tls',
  redirected: 'connections.reason.redirected',
  auth: 'connections.reason.auth',
  rate_limited: 'connections.reason.rate_limited',
  upstream_error: 'connections.reason.upstream_error',
  too_large: 'connections.reason.too_large',
  endpoint_missing: 'connections.reason.endpoint_missing',
  request_rejected: 'connections.reason.request_rejected',
  tools_need_responses: 'connections.reason.tools_need_responses',
  not_streaming: 'connections.reason.not_streaming',
  no_tool_call: 'connections.reason.no_tool_call',
  missing_call_id: 'connections.reason.missing_call_id',
  wrong_tool_arguments: 'connections.reason.wrong_tool_arguments',
  no_final_answer: 'connections.reason.no_final_answer',
  stream_error: 'connections.reason.stream_error',
  incomplete_stream: 'connections.reason.incomplete_stream',
  unexpected_status: 'connections.reason.unexpected_status',
  invalid_response: 'connections.reason.invalid_response',
};
/** Localize only known categories; never display arbitrary upstream text. */
export function connectionReason(category: string | null | undefined, t: Translator): string {
  return t(category && Object.hasOwn(REASONS, category) ? REASONS[category] : 'connections.error');
}

const API_NAMES: Readonly<Record<ModelProtocol, string>> = {
  chat_completions: 'Chat Completions',
  responses: 'Responses',
  anthropic_messages: 'Anthropic Messages',
};

/** Each API check in `protocols` that did not pass, with what it found. */
function failedChecks(
  status: ModelStatus,
  protocols: readonly ModelProtocol[],
  t: Translator,
): string[] {
  return protocols
    .filter((protocol) => Object.hasOwn(API_NAMES, protocol))
    .filter((protocol) => status.protocols[protocol]?.status !== 'supported')
    .map((protocol) =>
      t('connections.checkFailed', {
        api: API_NAMES[protocol],
        reason: connectionReason(status.protocols[protocol]?.category, t),
      }),
    );
}

/**
 * Why the agents a model works without cannot use it: one line per group of agents that failed the
 * same checks. None for a model no agent can use.
 */
export function unavailableLines(status: ModelStatus, t: Translator): string[] {
  if (!status.runtimes.length) return [];
  const groups = new Map<string, { agents: string[]; checks: string[] }>();
  for (const [runtime, protocols] of Object.entries(status.unavailable ?? {})) {
    const checks = failedChecks(status, protocols, t);
    if (!checks.length) continue;
    const key = checks.join('\n');
    const group = groups.get(key) ?? { agents: [], checks };
    group.agents.push(runtime);
    groups.set(key, group);
  }
  return [...groups.values()].map(({ agents, checks }) =>
    t('connections.notWith', { agents: connectionAgentNames(agents), checks: checks.join(' ') }),
  );
}

interface AgentLine {
  runtime: string;
  name: string;
  works: boolean;
  /** Each API check the agent needed that did not pass, with what it found. */
  reason: string;
}

/** A model's agents, one line each: those it works with, then those it does not. */
export function agentLines(status: ModelStatus, t: Translator): AgentLine[] {
  const lines: AgentLine[] = status.runtimes.map((runtime) => ({
    runtime,
    name: connectionAgentName(runtime),
    works: true,
    reason: '',
  }));
  for (const [runtime, protocols] of Object.entries(status.unavailable ?? {})) {
    if (status.runtimes.includes(runtime)) continue;
    lines.push({
      runtime,
      name: connectionAgentName(runtime),
      works: false,
      reason: failedChecks(status, protocols, t).join(' '),
    });
  }
  return lines;
}
