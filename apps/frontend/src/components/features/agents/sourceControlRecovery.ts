/**
 * The control plane retries loading its GitHub App at this interval. Kept out of
 * `@/lib/api/agents` so a test mocking that module cannot turn it into `undefined`, which
 * `setInterval` reads as zero.
 */
export const SOURCE_CONTROL_RECHECK_MS = 30_000;
