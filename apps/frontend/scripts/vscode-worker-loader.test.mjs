import { readFileSync } from 'node:fs';
import { createRequire } from 'node:module';
import { expect, it } from 'vitest';

const require = createRequire(import.meta.url);
const importScriptsAsText = require('./vscode-worker-loader.js');
const resourcePath =
  require.resolve('@codingame/monaco-vscode-api/vscode/vs/workbench/api/worker/extensionHostWorker');

it('has an extension’s worker read its script as text', () => {
  const changed = importScriptsAsText.call({ resourcePath }, readFileSync(resourcePath, 'utf8'));
  expect(changed).toContain("new Blob([request.responseText], { type: 'text/javascript' })");
});

it('stops the build when VS Code starts workers in another way', () => {
  expect(() => importScriptsAsText.call({ resourcePath: '/x/a.js' }, '')).toThrow('/x/a.js');
});
