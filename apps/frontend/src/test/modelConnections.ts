import type { ModelConnection, ModelConnectionList, ModelStatus } from '@/lib/api/modelConnections';

export function connectionList(
  connections: ModelConnection[],
  overrides: Partial<ModelConnectionList> = {},
): ModelConnectionList {
  return {
    configured: true,
    enabled: true,
    max_models: 16,
    connections,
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
    updated_at: '2026-10-28T00:00:00Z',
    ...changes,
  };
}
