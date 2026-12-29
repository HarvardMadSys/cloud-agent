import type {
  OperatorModelConnection,
  OperatorModelConnectionList,
  OperatorModelPrices,
} from '@/lib/api/adminOperatorModels';
import type { ModelStatus } from '@/lib/api/modelConnections';
import { APIError } from '@/lib/utils/errors';

export const PROVIDED_ID = 'oconn_0123456789abcdef0123456789abcdef';

export function readyModel(model: string): ModelStatus {
  return {
    model,
    status: 'ready',
    category: null,
    message: '',
    runtimes: ['claude-code', 'codex'],
    paths: [],
    protocols: {},
    checked_at: '2026-11-12T00:00:00Z',
    efforts: {},
    efforts_checked_at: null,
    agent_efforts: {},
  };
}

export function refusedModel(model: string, category = 'auth'): ModelStatus {
  return { ...readyModel(model), status: 'failed', category, runtimes: [] };
}

export function priced(overrides: Partial<OperatorModelPrices> = {}): OperatorModelPrices {
  return {
    input_price: 2_800_000,
    output_price: 11_200_000,
    cache_read_price: null,
    cache_write_price: null,
    ...overrides,
  };
}

export function providedConnection(
  overrides: Partial<OperatorModelConnection> = {},
): OperatorModelConnection {
  const models = overrides.models ?? ['house-fast', 'house-deep'];
  return {
    id: PROVIDED_ID,
    name: 'House models',
    base_url: 'https://api.example.com/v1',
    models,
    enabled: false,
    prices: {},
    model_status: models.map(readyModel),
    model_notes: {},
    key_refused_at: null,
    created_at: '2026-11-12T00:00:00Z',
    updated_at: '2026-11-12T00:00:00Z',
    ...overrides,
  };
}

export const PRICED: Pick<OperatorModelConnection, 'prices'> = {
  prices: { 'house-fast': priced(), 'house-deep': priced() },
};

export function providedList(
  connections: OperatorModelConnection[] = [providedConnection()],
  overrides: Partial<OperatorModelConnectionList> = {},
): OperatorModelConnectionList {
  return { connections, relay_hosts: 1, feature_enabled: true, ...overrides };
}

export function refusal(
  code: string,
  message: string,
  status: number,
  details?: Record<string, unknown>,
): APIError {
  return new APIError(code, message, status, details);
}
