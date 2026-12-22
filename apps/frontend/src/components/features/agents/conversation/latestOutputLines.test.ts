import { describe, expect, it } from 'vitest';

import { latestOutputLines } from './latestOutputLines';

describe('a running call’s latest output lines', () => {
  it('keeps the last lines, without trailing blank ones', () => {
    expect(latestOutputLines('a\nb\nc\nd\n\n')).toEqual(['b', 'c', 'd']);
    expect(latestOutputLines('only')).toEqual(['only']);
    expect(latestOutputLines('\n\n')).toEqual([]);
  });

  it('reads colours and carriage returns as a terminal shows them', () => {
    const escape = String.fromCharCode(27);
    expect(latestOutputLines(`${escape}[32mok${escape}[0m\n10%\r50%\r100%\n`)).toEqual([
      'ok',
      '100%',
    ]);
  });

  // A pty ends its lines with CRLF, and a progress bar ends its chunk with the
  // "\r" it redraws after.
  it('keeps lines that end in a carriage return', () => {
    expect(latestOutputLines('build ok\r\ntest ok\r\n')).toEqual(['build ok', 'test ok']);
    expect(latestOutputLines('step 1\n10%\r50%\r')).toEqual(['step 1', '50%']);
  });
});
