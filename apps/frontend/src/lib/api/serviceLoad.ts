import type { ApiSchemas } from './generated';
import { getJson } from './request';

/** `busy`: a task may start slower. `full`: a new task waits for a free place. */
export type ServiceLoad = ApiSchemas['ServiceLoadResponse']['level'];

/** How loaded the service is now. The service answers `normal` when it cannot tell. */
export async function getServiceLoad(signal?: AbortSignal): Promise<ServiceLoad> {
  const { level } = await getJson<ApiSchemas['ServiceLoadResponse']>(
    '/v1/agent/service-load',
    signal,
  );
  return level;
}
