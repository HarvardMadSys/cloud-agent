import 'server-only';

const READ_BUDGET_MS = 400;

/** The control plane's address, or '' where only the browser reaches it. */
export const controlPlaneUrl = () =>
  (process.env['AGENT_CONTROL_PLANE_URL'] || '').replace(/\/+$/, '');

/**
 * What `parse` makes of a public control-plane answer, or null when there is none in time: a slow
 * or unavailable control plane must not hold up a page. The deadline bounds the JSON body too,
 * even if cancellation is delayed.
 */
export async function readPublic<T>(
  url: string,
  parse: (value: unknown) => T | null,
): Promise<T | null> {
  const controller = new AbortController();
  let timer: ReturnType<typeof setTimeout> | undefined;
  const deadline = new Promise<null>((resolve) => {
    timer = setTimeout(() => {
      resolve(null);
      controller.abort();
    }, READ_BUDGET_MS);
  });
  const read = async () => {
    const response = await fetch(url, { cache: 'no-store', signal: controller.signal });
    return response.ok ? parse(await response.json()) : null;
  };
  try {
    return await Promise.race([read(), deadline]);
  } catch {
    return null;
  } finally {
    clearTimeout(timer);
  }
}
