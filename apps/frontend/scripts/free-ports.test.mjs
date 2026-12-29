import { createServer } from 'node:net';
import { describe, expect, it } from 'vitest';
import { FIRST_PORT, freePorts, LAST_PORT } from './free-ports.mjs';

const listen = (port) =>
  new Promise((resolve, reject) => {
    const server = createServer();
    server.once('error', reject);
    server.listen(port, '127.0.0.1', () => resolve(server));
  });
const close = (server) => new Promise((resolve) => server.close(resolve));

describe('free ports', () => {
  it('finds different ports outside the range of outgoing connections, and lets go of them', async () => {
    const ports = await freePorts(4);
    expect(new Set(ports).size).toBe(4);
    for (const port of ports) {
      expect(port).toBeGreaterThanOrEqual(FIRST_PORT);
      expect(port).toBeLessThanOrEqual(LAST_PORT);
    }
    const servers = await Promise.all(ports.map(listen));
    await Promise.all(servers.map(close));
  });

  it('passes over a port that is taken, by another program or by itself', async () => {
    const [taken, first, second] = await freePorts(3);
    const other = await listen(taken);
    const drawn = [taken, first, first, second];
    expect(await freePorts(2, { draw: () => drawn.shift() })).toEqual([first, second]);
    await close(other);
  });

  it('passes over a port that a server which starts later was given', async () => {
    const [given, free] = await freePorts(2);
    const drawn = [given, free];
    expect(await freePorts(1, { besides: [given], draw: () => drawn.shift() })).toEqual([free]);
  });

  it('gives up when every port it tries is taken', async () => {
    const [taken] = await freePorts(1);
    const other = await listen(taken);
    await expect(freePorts(1, { draw: () => taken })).rejects.toThrow('EADDRINUSE');
    await close(other);
  });
});
