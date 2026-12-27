import { describe, expect, it } from 'vitest';
import { validateMcpAuthorizationUrl } from './mcpSignInUrl';

describe('MCP browser authorization URL validation', () => {
  it.each([
    'JaVaScRiPt:alert(document.domain)',
    'data:text/html,<script>alert(1)</script>',
    'http://localhost:8080/authorize',
    '/authorize',
    '//login.example.com/authorize',
    'https:login.example.com/authorize',
    'https:///authorize',
    'https://login.example.com:65536/authorize',
    'https://user:password@login.example.com/authorize',
    'https://@login.example.com/authorize',
    'https://login.example.com/authorize#fragment',
    'https://login.example.com\\authorize',
    'https://login.\nexample.com/authorize',
    ' https://login.example.com/authorize',
    'https://login.example.com/authorize\u0000',
  ])('rejects an unsafe or ambiguous redirect: %s', (value) => {
    expect(() => validateMcpAuthorizationUrl(value)).toThrow('unsafe sign-in address');
  });

  it.each([
    'https://auth.example.com/authorize',
    'HTTPS://Login.other.example/authorize?prompt=consent',
    'https://[::1]:8443/authorize',
  ])('preserves a valid absolute HTTPS destination: %s', (value) => {
    expect(validateMcpAuthorizationUrl(value)).toBe(value);
  });
});
