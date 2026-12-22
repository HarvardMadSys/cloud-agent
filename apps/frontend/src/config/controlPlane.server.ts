import 'server-only';

const READ_BUDGET_MS = 400;

/** The control plane's address, or '' where only the browser reaches it. */
export const controlPlaneUrl = () =>
  (process.env['AGENT_CONTROL_PLANE_URL'] || '').replace(/\/+$/, '');

/**
 * What `read` makes of a control-plane answer, or null when there is none in time: a slow or
 * unavailable control plane must not hold up a page. The deadline bounds the JSON body too, even if
 * cancellation is delayed.
 */
export async function readInTime<T>(
  read: (signal: AbortSignal) => Promise<T | null>,
): Promise<T | null> {
  const controller = new AbortController();
  let timer: ReturnType<typeof setTimeout> | undefined;
  const deadline = new Promise<null>((resolve) => {
    timer = setTimeout(() => {
      resolve(null);
      controller.abort();
    }, READ_BUDGET_MS);
  });
  try {
    return await Promise.race([read(controller.signal), deadline]);
  } catch {
    return null;
  } finally {
    clearTimeout(timer);
  }
}

/** What `parse` makes of a public answer, which no request's cookie or account is sent for. */
export function readPublic<T>(url: string, parse: (value: unknown) => T | null): Promise<T | null> {
  return readInTime(async (signal) => {
    const response = await fetch(url, { cache: 'no-store', signal });
    return response.ok ? parse(await response.json()) : null;
  });
}
