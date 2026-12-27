import { readFileSync } from 'node:fs';
import { createRequire } from 'node:module';
import path from 'node:path';
import { describe, expect, it } from 'vitest';

const require = createRequire(import.meta.url);
const limitNetwork = require('./vscode-network-loader.js');
const requestService =
  require.resolve('@codingame/monaco-vscode-base-service-override/vscode/vs/workbench/services/request/browser/requestService');

function load(resourcePath, source = readFileSync(resourcePath, 'utf8')) {
  const context = path.dirname(resourcePath);
  const utils = { contextify: (from, to) => path.relative(from, to) };
  return limitNetwork.call({ resourcePath, context, utils }, source);
}

describe('the loader that limits the network of VS Code’s modules', () => {
  it('reaches the module whose command fetches any address for an extension', () => {
    const changed = load(requestService);
    expect(changed).toContain('_workbench.fetchJSON');
    expect(changed).toMatch(/^import \{ fetch \} from "[^"]*\/agents\/vscode\/editorNetwork\.ts";/);
  });

  it('leaves a module alone that has a method of the name only', () => {
    const source = 'export const read = (source) => source.fetch();';
    expect(load('/x/a.js', source)).toBe(source);
  });

  it('stops the build where it cannot replace the browser’s', () => {
    expect(() => load('/x/a.js', 'module.exports = () => new WebSocket(address);')).toThrow(
      '/x/a.js uses WebSocket and is not an ES module.',
    );
  });
});
