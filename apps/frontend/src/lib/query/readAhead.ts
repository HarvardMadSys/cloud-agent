/** Reads something a page opens with, where it is not kept yet. */
export type Preload = (account: string) => Promise<unknown>;

/** Half of what a browser opens to one server over HTTP/1.1, so a page's own reads never queue. */
const AT_ONCE = 3;

/**
 * Sends `preloads` in their order, a few at a time. The function returned sends no more; what is
 * under way ends.
 */
export function readAhead(preloads: readonly Preload[], account: string): () => void {
  let stopped = false;
  const waiting = [...preloads];
  const work = async () => {
    while (!stopped && waiting.length) await waiting.shift()?.(account);
  };
  for (let line = 0; line < AT_ONCE; line += 1) void work();
  return () => {
    stopped = true;
  };
}
