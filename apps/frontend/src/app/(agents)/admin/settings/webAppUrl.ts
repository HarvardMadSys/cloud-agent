/** Every sign-in callback and emailed link is built from it. */
export const WEB_APP_URL = 'web_base_url';

/**
 * The origin a Web app URL names when it is not `served`; null when they match or it names none.
 * The control plane never uses a request's own address for these links. Another origin can be
 * intended (an alias of the same app), so the page warns and does not refuse.
 */
export function otherWebOrigin(value: unknown, served: string): string | null {
  if (typeof value !== 'string' || !value.trim()) return null;
  let origin: string;
  try {
    origin = new URL(value.trim()).origin;
  } catch {
    return null;
  }
  return origin === 'null' || origin === served ? null : origin;
}

export function webAppUrlWarning(value: unknown): string | null {
  if (typeof window === 'undefined') return null;
  const served = window.location.origin;
  const other = otherWebOrigin(value, served);
  return other
    ? `This console is open at ${served}, but the Web app URL is ${other}. Sign-in callbacks and links in emails are built from the Web app URL. If ${other} is not another address of this app, change it.`
    : null;
}
