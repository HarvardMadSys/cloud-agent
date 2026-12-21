import { spawn } from 'node:child_process';
import { createServer } from 'node:net';
import { browserTestWorkers, refuseWorkersFlag } from './browser-test-ports.mjs';

const args = process.argv.slice(2);
refuseWorkersFlag(args);

// Every checkout gets its own ports, one per worker. Never attach the test to
// an existing app. The reservations stay open until all are made, so no two
// workers are handed the same port.
const reservations = await Promise.all(
  Array.from({ length: browserTestWorkers() }, async () => {
    const reservation = createServer();
    await new Promise((resolve, reject) => {
      reservation.once('error', reject);
      reservation.listen(0, '127.0.0.1', resolve);
    });
    return reservation;
  }),
);
const ports = reservations.map((reservation) => reservation.address().port);
await Promise.all(
  reservations.map((reservation) => new Promise((resolve) => reservation.close(resolve))),
);
const child = spawn(process.execPath, ['node_modules/@playwright/test/cli.js', 'test', ...args], {
  stdio: 'inherit',
  env: { ...process.env, CLOUD_AGENT_E2E_PORTS: ports.join(',') },
});
for (const signal of ['SIGINT', 'SIGTERM']) process.on(signal, () => child.kill(signal));
child.on('error', (error) => {
  console.error(error);
  process.exitCode = 1;
});
child.on('exit', (code) => {
  process.exitCode = code ?? 1;
});
