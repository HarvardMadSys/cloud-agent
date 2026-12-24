import type { ApiSchemas } from '@/lib/api/generated';
import type { ModelConnection, ModelConnectionList, ModelStatus } from '@/lib/api/modelConnections';
import type { Sent } from '@/lib/api/sent';

export function connectionList(
  connections: ModelConnection[],
  overrides: Partial<ModelConnectionList> = {},
): ModelConnectionList {
  return {
    configured: true,
    enabled: true,
    checks_per_hour: 20,
    max_models: 16,
    connections,
    sign_in: null,
    ...overrides,
  };
}

/** A model Codex can use, as its verification stored it. */
export function readyModel(model: string, changes: Partial<ModelStatus> = {}): ModelStatus {
  return {
    model,
    status: 'ready',
    category: null,
    message: '',
    runtimes: ['codex'],
    paths: [],
    protocols: {},
    checked_at: '2026-10-28T00:00:00Z',
    efforts: {},
    efforts_checked_at: null,
    agent_efforts: {},
    ...changes,
  };
}

/** A saved connection, on, with one model. */
export function modelConnection(changes: Partial<ModelConnection> = {}): ModelConnection {
  return {
    id: `mconn_${'a'.repeat(32)}`,
    name: 'My provider',
    base_url: 'https://provider.example/v1',
    models: ['m1'],
    enabled: true,
    has_api_key: true,
    model_status: [],
    runtimes: ['codex'],
    relayed: false,
    created_at: '2026-10-28T00:00:00Z',
    updated_at: '2026-10-28T00:00:00Z',
    ...changes,
  };
}

/** What one API's check found, with no diagnostic. */
export function protocolResult(
  status: string,
  category: string,
): Sent<ApiSchemas['ProtocolResultView']> {
  return { status, category, message: '', http_status: null };
}

/** The reasoning levels one API's listing declared. */
export function effortFact(levels: string[]): Sent<ApiSchemas['EffortFactView']> {
  return { status: 'supported', levels, source: '', reason: '' };
}

/** How one agent reaches a model through the member's helper. */
export function agentPath(runtime: string): Sent<ApiSchemas['AgentPathView']> {
  return {
    runtime,
    mode: 'translated',
    client_protocol: 'chat_completions',
    upstream_protocol: 'chat_completions',
  };
}
