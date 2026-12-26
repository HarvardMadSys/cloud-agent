import { describe, expect, it } from 'vitest';
import { parseCliSignInOutput, signInFlowKind, stripAnsi } from './parseCliSignInOutput';

describe('parseCliSignInOutput', () => {
  it('classifies device-code vs paste-code runtimes', () => {
    expect(signInFlowKind('grok')).toBe('device-code');
    expect(signInFlowKind('codex')).toBe('device-code');
    expect(signInFlowKind('muse')).toBe('device-code');
    expect(signInFlowKind('claude-code')).toBe('paste-code');
    expect(signInFlowKind('antigravity')).toBe('paste-code');
  });

  it('extracts official URL and device code from Grok Build ANSI output', () => {
    const raw =
      '\x1b[1mSign in to Grok\x1b[0m\r\n' +
      'Open \x1b[34mhttps://accounts.x.ai/device\x1b[0m\r\n' +
      'Enter code: \x1b[32mK9P4-M2X7\x1b[0m\r\n';
    const parsed = parseCliSignInOutput('grok', raw);
    expect(parsed.url).toBe('https://accounts.x.ai/device');
    expect(parsed.code).toBe('K9P4-M2X7');
    expect(stripAnsi(raw)).toContain('K9P4-M2X7');
  });

  it('extracts 3-line wrapped OAuth URLs for Claude Code and never extracts a device code', () => {
    const raw =
      'Open this link to sign in:\r\n' +
      'https://claude.ai/oauth/authorize?client_id=abc123&\n' +
      'state=XYZ9-1234&redirect_uri=https%3A%2F%2Fclaude.ai%2Fcallback&\n' +
      'scope=org&response_type=code\r\n';
    const parsed = parseCliSignInOutput('claude-code', raw);
    expect(parsed.url).toBe(
      'https://claude.ai/oauth/authorize?client_id=abc123&state=XYZ9-1234&redirect_uri=https%3A%2F%2Fclaude.ai%2Fcallback&scope=org&response_type=code',
    );
    expect(parsed.code).toBeNull();
  });

  it('ignores URLs outside the vendor allowlist', () => {
    const raw = 'Visit https://evil.example.com/phish and enter code ABCD-1234\r\n';
    const parsed = parseCliSignInOutput('grok', raw);
    expect(parsed.url).toBeNull();
    expect(parsed.code).toBe('ABCD-1234');
  });
});
