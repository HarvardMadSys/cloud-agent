// Runs the real `next.config.js` in a subprocess: the rule throws while the module loads.

import { execFileSync } from 'node:child_process';
import { fileURLToPath } from 'node:url';

import { describe, expect, it } from 'vitest';

const CONFIG_PATH = fileURLToPath(new URL('../../next.config.js', import.meta.url));

interface Loaded {
  ok: boolean;
  output: string;
}

/** The inherited environment is not used: a developer's own exports must not decide the result. */
function loadVariant(apiUrl: string): Loaded {
  try {
    const output = execFileSync(
      process.execPath,
      ['-e', `require(${JSON.stringify(CONFIG_PATH)})`],
      {
        env: {
          // Next's own types require this key; the config file does not read it.
          NODE_ENV: process.env.NODE_ENV || 'test',
          PATH: process.env.PATH,
          NEXT_PUBLIC_AGENT_API_URL: apiUrl,
        },
        encoding: 'utf8',
        stdio: ['ignore', 'pipe', 'pipe'],
      },
    );
    return { ok: true, output };
  } catch (error) {
    const failure = error as { stdout?: string; stderr?: string };
    return { ok: false, output: `${failure.stdout ?? ''}${failure.stderr ?? ''}` };
  }
}

describe('the browser API-prefix assertion', () => {
  it.each([
    ['the same-origin prefix', '/api'],
    ['a trailing slash', '/api/'],
  ])('accepts %s', (_case, apiUrl) => {
    expect(loadVariant(apiUrl).ok).toBe(true);
  });

  it.each([
    ['the retired /agents prefix', '/agents/api'],
    ['any other relative prefix', '/v1'],
  ])('refuses %s', (_case, apiUrl) => {
    expect(loadVariant(apiUrl).ok).toBe(false);
  });

  it('names the value it got and the one it needs', () => {
    const { output } = loadVariant('/agents/api');
    expect(output).toContain('NEXT_PUBLIC_AGENT_API_URL');
    expect(output).toContain('"/agents/api"');
    expect(output).toContain('"/api"');
  });

  it('leaves an absolute prefix alone', () => {
    // Needs CORS with credentials on the control plane, which is the deployment's decision.
    expect(loadVariant('https://api.example.org').ok).toBe(true);
  });

  it('leaves an unset prefix alone', () => {
    expect(loadVariant('').ok).toBe(true);
  });
});
