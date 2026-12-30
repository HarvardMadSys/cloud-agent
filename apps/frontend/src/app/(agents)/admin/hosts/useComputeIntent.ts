import { useRef } from 'react';

import { getComputeOperations, type ComputeOperation } from '@/lib/api/compute';

/** The operation that a request started, looked up by its id where the answer to it was lost. */
export async function operationOf(
  requestId: string,
  request: (requestId: string) => Promise<{ operation: ComputeOperation }>,
): Promise<ComputeOperation> {
  try {
    return (await request(requestId)).operation;
  } catch (error) {
    try {
      const { operations } = await getComputeOperations(requestId);
      const started = operations.find((item) => item.request_id === requestId);
      if (started) return started;
    } catch {
      // Whether it arrived is not known, and the first failure says why.
    }
    throw error;
  }
}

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
    // The id is kept while the result is not known.
    const requestId = (requestIds.current[kind] ??= crypto.randomUUID());
    onOperation(await operationOf(requestId, request));
  }
  /** Lets the next request of this kind start an operation of its own. */
  const forgetIntent = (kind: string) => {
    delete requestIds.current[kind];
  };
  return { intend, forgetIntent };
}
