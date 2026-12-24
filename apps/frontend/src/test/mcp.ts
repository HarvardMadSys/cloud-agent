import type {
  McpBindingApi,
  McpCapabilityApi,
  McpCapabilityKind,
  McpConnectionApi,
  McpImportDraftApi,
} from '@/lib/api/mcp';

/** A discovered capability. */
export function mcpCapability(
  kind: McpCapabilityKind,
  name: string,
  description = '',
): McpCapabilityApi {
  return { kind, name, description };
}

/** A tested remote connection signed in with OAuth. */
export function mcpConnection(overrides: Partial<McpConnectionApi> = {}): McpConnectionApi {
  return {
    id: 1,
    label: 'Notion',
    template: null,
    transport: 'streamable-http',
    location: 'remote',
    url: null,
    argv: [],
    auth_kind: 'oauth',
    status: 'active',
    enabled: true,
    error_kind: 'none',
    error_detail: null,
    account_label: null,
    has_credential: true,
    secret_hint: null,
    config_revision: 1,
    authorization_epoch: 1,
    server_name: 'notion',
    server_version: '1.0.0',
    protocol_version: '2025-06-18',
    tool_count: 2,
    resource_count: 0,
    prompt_count: 0,
    ...overrides,
  };
}

/** A thread's use of a usable remote connection that has no rules yet. */
export function mcpBinding(overrides: Partial<McpBindingApi> = {}): McpBindingApi {
  return {
    connection_id: 7,
    connection_label: 'Notes',
    location: 'remote',
    alias: 'notes',
    enabled: true,
    selection_pending: false,
    available: true,
    error: null,
    capabilities: [],
    tools: {},
    resources: {},
    prompts: {},
    ...overrides,
  };
}

/** A pasted remote server that carries no secret and runs no package. */
export function mcpImportDraft(overrides: Partial<McpImportDraftApi> = {}): McpImportDraftApi {
  return {
    label: 'docs',
    transport: 'streamable-http',
    location: 'remote',
    url: 'https://docs.example.com/mcp',
    argv: [],
    env_names: [],
    headers: [],
    secrets: [],
    paths: [],
    package: null,
    warnings: [],
    ...overrides,
  };
}
