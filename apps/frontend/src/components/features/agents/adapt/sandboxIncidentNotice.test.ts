import { describe, expect, it } from 'vitest';

import { sandboxIncidentMessage, sandboxIncidentText } from './sandboxIncidentNotice';

const line = (payload: Record<string, unknown>) =>
  sandboxIncidentText(sandboxIncidentMessage(payload));

describe('sandbox incident lines', () => {
  it('say what broke the turn in plain words', () => {
    expect(line({ incident: 'out_of_memory' })).toBe(
      'The environment ran out of memory, and some processes were stopped.',
    );
    expect(line({ incident: 'container_exited' })).toContain('starts again with your next message');
    expect(
      line({
        incident: 'mcp_server_failed',
        alias: 'docs',
        server_phase: 'start',
      }),
    ).toBe('docs could not start, so its tools were not available.');
    expect(
      line({
        incident: 'mcp_server_failed',
        alias: 'docs',
        server_phase: 'crashed',
      }),
    ).toBe('docs stopped unexpectedly. It starts again when it is next used.');
    expect(line({ incident: 'mcp_server_failed' })).toBe(
      'A tool server could not start, so its tools were not available.',
    );
  });

  it('say that a stop left no copy of the environment', () => {
    for (const kind of ['archive_too_large', 'checkpoint_too_large']) {
      expect(line({ incident: kind })).toBe(
        'The environment is too large for a copy to be kept. If its server shuts down, its files are lost. Push or download the work you need.',
      );
    }
    expect(line({ incident: 'checkpoint_no_space' })).toContain('had no room to keep a copy');
    expect(line({ incident: 'checkpoint_failed' })).toBe(
      'No copy of the environment could be kept. If its server shuts down, its files are lost. Push or download the work you need.',
    );
  });

  it('read generically for a kind this release does not know', () => {
    expect(line({ incident: 'something_new' })).toBe('Something went wrong in the environment.');
    expect(line({ incident: '__proto__' })).toBe('Something went wrong in the environment.');
  });
});
