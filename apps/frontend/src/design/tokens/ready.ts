/**
 * What `ready:` matches: a control that can be used now, neither disabled nor held. A held one is
 * `aria-disabled`, which keeps the focus, and is `:enabled` all the same. So its hover is
 * `ready:hover:`, not `hover:` or `enabled:hover:`.
 */
export const READY = "&:not(:disabled, [aria-disabled='true'])";
