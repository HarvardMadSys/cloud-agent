// What the control plane answers for owner model connections, for browser
// fixtures. Statuses mirror `application.model_connection_status`.

export const ALL_AGENTS = ['claude-code', 'codex', 'kilo', 'opencode', 'pi'];

export function unverified(model: string) {
  return {
    model,
    status: 'unverified',
    category: null as string | null,
    message: '',
    runtimes: [] as string[],
    paths: [] as Record<string, string>[],
    protocols: {} as Record<string, Record<string, unknown>>,
    checked_at: null as string | null,
    efforts: {} as Record<string, Record<string, unknown>>,
    efforts_checked_at: null as string | null,
  };
}

const supported = { status: 'supported', category: 'supported', message: '', http_status: null };
const missing = {
  status: 'unsupported',
  category: 'endpoint_missing',
  message: 'The provider has no such endpoint at this Base URL.',
  http_status: 404,
};

/** Only Chat Completions works: Codex and Claude Code reach it translated. */
export function chatOnly(model: string) {
  return {
    ...unverified(model),
    status: 'ready',
    runtimes: ALL_AGENTS,
    paths: [
      {
        runtime: 'claude-code',
        mode: 'translated',
        client_protocol: 'anthropic_messages',
        upstream_protocol: 'chat_completions',
      },
      {
        runtime: 'codex',
        mode: 'translated',
        client_protocol: 'responses',
        upstream_protocol: 'chat_completions',
      },
      ...['kilo', 'opencode', 'pi'].map((runtime) => ({
        runtime,
        mode: 'direct',
        client_protocol: 'chat_completions',
        upstream_protocol: 'chat_completions',
      })),
    ],
    protocols: { chat_completions: supported, responses: missing, anthropic_messages: missing },
    checked_at: '2026-10-28T08:00:00Z',
  };
}

/** Only Anthropic Messages works: Claude Code natively, and nothing else. */
export function messagesOnly(model: string) {
  return {
    ...unverified(model),
    status: 'ready',
    runtimes: ['claude-code'],
    paths: [
      {
        runtime: 'claude-code',
        mode: 'direct',
        client_protocol: 'anthropic_messages',
        upstream_protocol: 'anthropic_messages',
      },
    ],
    protocols: { chat_completions: missing, responses: missing, anthropic_messages: supported },
    checked_at: '2026-10-28T08:00:00Z',
  };
}

type Status = ReturnType<typeof unverified>;

/** A model whose verification found no API an agent can use. */
export function refusedStatus(model: string, message: string, category = 'no_tool_call') {
  return { ...unverified(model), status: 'unsupported', category, message };
}

/** The 422 a save answers when a model could not be verified: nothing was stored. */
export function verificationRefusal(models: Status[]) {
  return {
    detail: {
      error: {
        type: 'model_connection_verification_failed',
        message: 'A model could not be verified for any agent. Nothing was saved.',
        models,
      },
    },
  };
}

/** A saved connection, with each model's status. */
export function connectionView(fields: {
  id: string;
  name: string;
  base_url: string;
  model_status: Status[];
  updated_at?: string;
}) {
  return {
    enabled: true,
    has_api_key: true,
    created_at: '2026-10-28',
    updated_at: '2026-10-28',
    ...fields,
    models: fields.model_status.map((status) => status.model),
    runtimes: [...new Set(fields.model_status.flatMap((status) => status.runtimes))].sort(),
  };
}

/** The owner's connection list, with the deployment's default limits. */
export function connectionList(
  connections: ReturnType<typeof connectionView>[],
  fields: { max_models?: number } = {},
) {
  return {
    configured: true,
    enabled: true,
    checks_per_hour: 20,
    max_models: 16,
    connections,
    ...fields,
  };
}

/**
 * What `/config` offers a composer for one connection: the agents that can run
 * each model and, beside them, each pair's reasoning levels. These providers
 * declared none, so every pair offers Auto alone.
 */
export function offers(modelRuntimes: Record<string, string[]>) {
  const auto = { status: 'unknown', levels: [] as string[], reason: 'not_read' };
  return {
    model_runtimes: modelRuntimes,
    model_efforts: Object.fromEntries(
      Object.entries(modelRuntimes).map(([model, runtimes]) => [
        model,
        Object.fromEntries(runtimes.map((runtime) => [runtime, auto])),
      ]),
    ),
  };
}

/**
 * All of `/config`, which the control plane always sends whole: its limits,
 * every agent able to take MCP servers, and nothing else offered. A spec
 * overrides what it exercises.
 */
export function agentConfig(fields: Record<string, unknown>) {
  return {
    environment_limits: {},
    skill_limits: {
      max_selected: 16,
      max_selection_bytes: 128 * 1024,
      max_skill_bytes: 64 * 1024,
      max_name_length: 80,
      max_description_length: 1024,
    },
    goal_limits: { max_objective_chars: 4000 },
    attachment_limits: {
      max_files: 50,
      max_file_bytes: 5 * 1024 * 1024,
      max_total_bytes: 20 * 1024 * 1024,
      max_path_length: 512,
      max_thread_files: 200,
      max_thread_bytes: 60 * 1024 * 1024,
    },
    repos: [],
    runtimes: [],
    mcp_runtimes: ALL_AGENTS,
    plugin_runtimes: [],
    runtime_reasoning_efforts: {},
    mcp_connections: [],
    default_model: null,
    default_model_connection_id: null,
    model_connections: [],
    provided_sources: [],
    subscription_sources: [],
    sign_in_only_runtimes: [],
    kept_sign_in_runtimes: [],
    model_connections_enabled: true,
    model_sign_in: null,
    kept_models: false,
    model_connection_required: false,
    disabled_model_connections: 0,
    github_connected: false,
    github_install_url: null,
    github_load_status: 'ready',
    ...fields,
  };
}
