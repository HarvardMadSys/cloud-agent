import { APIError } from '@/lib/utils/errors';

/** What a read answers, or `none` where the server says there is no such thing. */
export async function orNone<T, N>(read: Promise<T>, none: N): Promise<T | N> {
  try {
    return await read;
  } catch (cause) {
    if (cause instanceof APIError && cause.statusCode === 404) return none;
    throw cause;
  }
}
