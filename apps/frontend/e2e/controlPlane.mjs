// The control plane as the web server itself asks it, before it renders a page: who a request's
// session belongs to. The session's value says how it answers.
import { createServer } from 'node:http';

/** The sessions of this control plane, in a request's `Cookie`. */
export const STUB_SESSION = /cloud_agent_local_session=(as-[\w-]+|ended|unanswered)(?:;|$)/;

export async function startControlPlane() {
  const server = createServer((req, res) => {
    const answer = (status, body) => {
      res.writeHead(status, { 'Content-Type': 'application/json', 'Cache-Control': 'no-store' });
      res.end(JSON.stringify(body));
    };
    if (req.url !== '/v1/session/me') return answer(404, { error: 'not_found' });
    const [, session] = STUB_SESSION.exec(req.headers.cookie ?? '') ?? [];
    if (session === 'unanswered') return undefined;
    if (!session?.startsWith('as-')) return answer(401, { error: 'unauthenticated' });
    const id = session.slice('as-'.length);
    // An account of this stub reads Chinese when its name says so.
    const locale = id.endsWith('-zh') ? 'zh-CN' : null;
    return answer(200, {
      id,
      email: `${id}@example.invalid`,
      identity: { label: id, locale },
      agent_access: {
        allowed: true,
        permissions: id.startsWith('admin') ? ['agent.use', 'agent.admin'] : ['agent.use'],
      },
    });
  });
  await new Promise((resolve, reject) => {
    server.once('error', reject);
    server.listen(0, '127.0.0.1', resolve);
  });
  return {
    url: `http://127.0.0.1:${server.address().port}`,
    close() {
      server.closeAllConnections();
      server.close();
    },
  };
}
