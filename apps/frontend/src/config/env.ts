/**
 * Control plane base URL, compiled into the image. Empty means same-origin, the shipped shape. A
 * cross-origin deployment must also arrange CORS with credentials on the control plane, because the
 * session is a cookie.
 */
export const agentApiBase = (process.env.NEXT_PUBLIC_AGENT_API_URL || '').replace(/\/+$/, '');

export const config = { apiBase: agentApiBase };
