import { whenIdle } from '@/lib/whenIdle';

/**
 * Once the browser is idle, loads the code that reads ahead and starts it. Where that code cannot
 * be loaded, each page reads for itself as it opens. The function returned stops it at any point.
 */
export function readAheadWhenIdle(
  load: () => Promise<(account: string) => () => void>,
  account: string,
): () => void {
  let left = false;
  let stop = () => {};
  const cancel = whenIdle(() => {
    load().then(
      (start) => {
        if (!left) stop = start(account);
      },
      () => undefined,
    );
  });
  return () => {
    left = true;
    cancel();
    stop();
  };
}
