import { useRef } from 'react';

import { getComputeOperations, type ComputeOperation } from '@/lib/api/compute';

/**
 * Asks for an operation on a server under one request id, which is kept until its answer is known:
 * asked again after a lost answer, it finds the operation that the first request started.
 */
export function useComputeIntent(onOperation: (operation: ComputeOperation) => void) {
  const requestIds = useRef<Record<string, string>>({});
  async function intend(
    kind: string,
    request: (requestId: string) => Promise<{ operation: ComputeOperation }>,
  ): Promise<void> {
    const requestId = (requestIds.current[kind] ??= crypto.randomUUID());
    try {
      onOperation((await request(requestId)).operation);
    } catch (error) {
      try {
        const recovered = await getComputeOperations(requestId);
        const operation = recovered.operations.find((item) => item.request_id === requestId);
        if (operation) {
          onOperation(operation);
          return;
        }
      } catch {
        /* Preserve the same intent ID when the result is not yet known. */
      }
      throw error;
    }
  }
  /** Lets the next request of this kind start an operation of its own. */
  const forgetIntent = (kind: string) => {
    delete requestIds.current[kind];
  };
  return { intend, forgetIntent };
}
