import { readFileSync } from 'node:fs';
import { createRequire } from 'node:module';
import { describe, expect, it } from 'vitest';

const require = createRequire(import.meta.url);
const addPreloadNonce = require('./preload-nonce-loader.js');
const resourcePath = require.resolve('next/dist/shared/lib/lazy-dynamic/preload-chunks.js');
const source = readFileSync(resourcePath, 'utf8');

describe('the loader that gives the preload links of next/dynamic a nonce', () => {
  it('changes the file of the installed Next', () => {
    const changed = addPreloadNonce.call({ resourcePath }, source);
    expect(changed).toMatch(/as: 'script',\s+fetchPriority: 'low',\s+nonce\s+}/);
  });

  it('stops the build when the lines it patches have changed', () => {
    const other = source.replace("fetchPriority: 'low'", "fetchPriority: 'high'");
    expect(() => addPreloadNonce.call({ resourcePath }, other)).toThrow(
      /preload-chunks\.js no longer has .* once\. See scripts\/preload-nonce-loader\.js/,
    );
  });

  it('stops the build when Next passes a nonce itself', () => {
    const fixed = source.replace(
      "fetchPriority: 'low'",
      "fetchPriority: 'low',\n                    nonce: workStore.nonce",
    );
    expect(() => addPreloadNonce.call({ resourcePath }, fixed)).toThrow(
      /passes a nonce itself\. Remove scripts\/preload-nonce-loader\.js/,
    );
  });
});
