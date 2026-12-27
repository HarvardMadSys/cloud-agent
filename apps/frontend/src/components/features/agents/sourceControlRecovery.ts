/**
 * The control plane retries loading its GitHub App at this interval. Kept out of
 * `@/lib/api/agents` so a test mocking that module cannot turn it into `undefined`, which
 * `setInterval` reads as zero.
 */
export const SOURCE_CONTROL_RECHECK_MS = 30_000;

/** The same while GitHub is still listing the account's repositories. */
export const REPOSITORIES_RECHECK_MS = 3_000;

/** How many of those reads may fail in a row before the page says so and stops. */
export const REPOSITORIES_RECHECKS_FAILED = 3;
