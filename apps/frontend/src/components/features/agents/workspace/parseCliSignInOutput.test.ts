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

  it.each([
    'The code expires in 15 minutes.\nABCD-1234',
    'Confirm the code matches:\n\n   ABCD-1234',
    'Enter the code displayed below\nABCD-1234',
    'ENTER CODE: ABCD-1234',
    'Enter this one-time code (expires in 15 minutes)\n   ABCD-1234',
  ])('takes no word of a sentence for the code: %j', (raw) => {
    expect(parseCliSignInOutput('codex', raw).code).toBe('ABCD-1234');
  });

  it('reads a labelled code without a hyphen, with or without digits', () => {
    expect(parseCliSignInOutput('muse', 'Your device code: K9P4M2X7').code).toBe('K9P4M2X7');
    expect(parseCliSignInOutput('muse', 'Your device code: KTPQMXZR').code).toBe('KTPQMXZR');
    expect(parseCliSignInOutput('muse', 'The code expires in 15 minutes.').code).toBeNull();
  });

  it.each(['UESR-9CJ9F', 'UESJ-HDVPV', 'UEUE-AETBD'])('reads the Codex code %s', (code) => {
    // As Codex 0.180.0 prints it. Some of its codes hold no digit.
    const raw =
      '\r\nWelcome to Codex [v\x1b[90m0.180.0\x1b[0m]\r\n' +
      "\x1b[90mOpenAI's command-line coding agent\x1b[0m\r\n\r\n" +
      'Follow these steps to sign in with ChatGPT using device code authorization:\r\n\r\n' +
      '1. Open this link in your browser and sign in to your account\r\n' +
      '   \x1b[94mhttps://auth.openai.com/codex/device\x1b[0m\r\n\r\n' +
      '2. Enter this one-time code \x1b[90m(expires in 15 minutes)\x1b[0m\r\n' +
      `   \x1b[94m${code}\x1b[0m\r\n\r\n` +
      '\x1b[90mContinue only if you started this login in Codex.\x1b[0m\r\n';
    expect(parseCliSignInOutput('codex', raw)).toMatchObject({
      url: 'https://auth.openai.com/codex/device',
      code,
    });
  });

  it('ignores URLs outside the vendor allowlist', () => {
    const raw = 'Visit https://evil.example.com/phish and enter code ABCD-1234\r\n';
    const parsed = parseCliSignInOutput('grok', raw);
    expect(parsed.url).toBeNull();
    expect(parsed.code).toBe('ABCD-1234');
  });

  it('joins at most six wrapped lines onto a URL', () => {
    const lines = ['https://claude.ai/oauth/authorize?a=', '1', '2', '3', '4', '5', '6', '7'];
    const parsed = parseCliSignInOutput('claude-code', lines.join('\n'));
    expect(parsed.url).toBe('https://claude.ai/oauth/authorize?a=123456');
  });

  it.each([
    ['prose', 'https://claude.ai/login?a=1\nPaste the code here', 'https://claude.ai/login?a=1'],
    ['a line after a space', 'https://claude.ai/login?a=1 \nPaste', 'https://claude.ai/login?a=1'],
    [
      'a line after a URL without a query',
      'https://claude.ai/login\nPaste',
      'https://claude.ai/login',
    ],
    ['another URL', 'https://claude.ai/login?a=1\nhttps://x.ai/b', 'https://claude.ai/login?a=1'],
  ])('does not join %s', (_what, raw, url) => {
    expect(parseCliSignInOutput('claude-code', raw).url).toBe(url);
  });

  it.each([
    ['URLs without a space between them', 'https://x.ai/?a='.repeat(1_000)],
    ['wrapped URLs', 'https://x.ai/?a=\nb\n'.repeat(8_000)],
    ['punctuation', `https://x.ai/${'.'.repeat(100_000)}a`],
    ['spaces after a label', `code${' '.repeat(100_000)}`],
  ])('reads a long run of %s without delay', (_what, raw) => {
    const started = performance.now();
    parseCliSignInOutput('grok', raw);
    expect(performance.now() - started).toBeLessThan(1_000);
  });
});
