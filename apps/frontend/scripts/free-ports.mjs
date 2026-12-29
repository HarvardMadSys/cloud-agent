import { randomInt } from 'node:crypto';
import { createServer } from 'node:net';

/**
 * Below the ports a system gives to outgoing connections (from 32768 on Linux, from 49152 on macOS
 * and Windows). One of those can be taken between this check and the start of the server it is for.
 */
export const FIRST_PORT = 20_000;
export const LAST_PORT = 29_999;
const TRIES = 50;

async function hold(candidate) {
  for (let left = TRIES; ; left -= 1) {
    const server = createServer();
    try {
      await new Promise((resolve, reject) => {
        server.once('error', reject);
        server.listen(candidate(), '127.0.0.1', resolve);
      });
      return server;
    } catch (error) {
      if (error.code !== 'EADDRINUSE' || left === 1) throw error;
    }
  }
}

/**
 * `count` different loopback ports that nothing listens on, for servers that start next. `besides`
 * are ports already given to servers that have not started yet.
 */
export async function freePorts(
  count,
  { besides = [], draw = () => randomInt(FIRST_PORT, LAST_PORT + 1) } = {},
) {
  const candidate = () => {
    let port = draw();
    while (besides.includes(port)) port = draw();
    return port;
  };
  const held = [];
  try {
    // Each stays open until all are found, so that no two are the same.
    while (held.length < count) held.push(await hold(candidate));
    return held.map((server) => server.address().port);
  } finally {
    await Promise.all(held.map((server) => new Promise((resolve) => server.close(resolve))));
  }
}
