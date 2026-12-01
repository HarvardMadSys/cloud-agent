import type { ModelConnection, ModelConnectionList } from '@/lib/api/modelConnections';

/**
 * An owner's connection list as the control plane answers it: connections
 * configured and on, with the deployment's default limits. A test overrides
 * what it exercises.
 */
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
    ...overrides,
  };
}
