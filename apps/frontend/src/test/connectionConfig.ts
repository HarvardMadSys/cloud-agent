import type {
  AgentConfigApi,
  ModelEffortOfferApi,
  ProvidedModelSourceApi,
  RepoBranchesApi,
} from '@/lib/api/agents';

export const TEST_CONNECTION = 'mconn_test';

const RUNTIMES = ['claude-code', 'codex', 'kilo', 'opencode', 'pi'];

export function agentConfig(overrides: Partial<AgentConfigApi> = {}): AgentConfigApi {
  return {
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
    },
    repos: [],
    repos_incomplete: false,
    repos_reading: false,
    repos_withheld: false,
    runtimes: [],
    mcp_runtimes: RUNTIMES,
    goal_runtimes: RUNTIMES,
    plugin_runtimes: [],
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
    vscode_enabled: false,
    vscode_extensions: [],
    weather_enabled: false,
    model_connection_required: false,
    disabled_model_connections: 0,
    runtime_reasoning_efforts: {},
    github_connected: false,
    github_install_url: null,
    github_load_status: 'ready',
    ...overrides,
  };
}

/** Auto alone, as for a provider whose listing declared no levels. */
export function undeclaredEfforts(
  modelRuntimes: Record<string, string[]>,
): Record<string, Record<string, ModelEffortOfferApi>> {
  return Object.fromEntries(
    Object.entries(modelRuntimes).map(([model, runtimes]) => [
      model,
      Object.fromEntries(
        runtimes.map((runtime) => [
          runtime,
          { status: 'unknown', levels: [], reason: 'not_read' } as ModelEffortOfferApi,
        ]),
      ),
    ]),
  );
}

export function offering(
  models: string[],
  runtimes: string[] = ['claude-code', 'codex', 'pi', 'opencode', 'kilo'],
): Pick<AgentConfigApi, 'model_connections' | 'model_connections_enabled'> {
  return {
    model_connections_enabled: true,
    model_connections: [
      {
        id: TEST_CONNECTION,
        name: 'Mine',
        models,
        model_runtimes: Object.fromEntries(models.map((model) => [model, runtimes])),
        model_efforts: undeclaredEfforts(
          Object.fromEntries(models.map((model) => [model, runtimes])),
        ),
      },
    ],
  };
}

/** A repository's branches as the server lists them, the first one its default. */
export function repoBranches(first: string, ...rest: string[]): RepoBranchesApi {
  return { default: first, branches: [first, ...rest], truncated: false };
}

export const TEST_PROVIDED = 'oconn_0123456789abcdef0123456789abcdef';

export function providedSource(
  models: string[],
  overrides: Partial<ProvidedModelSourceApi> = {},
  runtimes: string[] = ['claude-code', 'codex', 'pi', 'opencode', 'kilo'],
): ProvidedModelSourceApi {
  return {
    id: TEST_PROVIDED,
    name: 'House models',
    models,
    model_runtimes: Object.fromEntries(models.map((model) => [model, runtimes])),
    model_efforts: undeclaredEfforts(Object.fromEntries(models.map((model) => [model, runtimes]))),
    model_prices: {},
    model_context_lengths: {},
    model_notes: {},
    ...overrides,
  };
}

/** What a message that waits is sent with: its composer's model, on `TEST_CONNECTION`, at Auto. */
export function waitingBody(prompt: string, more: object = {}) {
  return {
    prompt,
    model: 'qwen-test',
    model_connection_id: TEST_CONNECTION,
    reasoning_effort: 'auto',
    ...more,
  };
}
