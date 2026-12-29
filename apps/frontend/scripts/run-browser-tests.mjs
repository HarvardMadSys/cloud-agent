import { spawn } from 'node:child_process';
import { browserTestWorkers, refuseWorkersFlag } from './browser-test-ports.mjs';
import { freePorts } from './free-ports.mjs';

const args = process.argv.slice(2);
refuseWorkersFlag(args);

const ports = await freePorts(browserTestWorkers());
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
