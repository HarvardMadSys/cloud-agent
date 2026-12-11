import type { AgentConfigApi, ModelEffortOfferApi, ProvidedModelSourceApi } from '@/lib/api/agents';

/** The connection a test's owner runs on. */
export const TEST_CONNECTION = 'mconn_test';

/** Every agent `/config` names, as this control plane registers them. */
const RUNTIMES = ['claude-code', 'codex', 'kilo', 'opencode', 'pi'];

/**
 * All of `/config`, which the control plane always sends whole: its limits,
 * every agent able to take MCP servers, and nothing else offered. A test
 * overrides what it exercises.
 */
export function agentConfig(overrides: Partial<AgentConfigApi> = {}): AgentConfigApi {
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
    },
    repos: [],
    runtimes: [],
    mcp_runtimes: RUNTIMES,
    plugin_runtimes: [],
    runtime_reasoning_efforts: {},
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
    ...overrides,
  };
}

/**
 * The offers `/config` sends beside `model_runtimes`, one per model and agent,
 * for a provider whose listing declared no levels: Auto alone.
 */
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

/** The configuration fields of an owner with one connection listing `models`. */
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

/** A connection the deployment provides, as a test's owner is offered it. */
export const TEST_PROVIDED = 'oconn_0123456789abcdef0123456789abcdef';

/** One provided source listing `models`, every agent able to run each. */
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
    ...overrides,
  };
}
