import { describe, expect, it } from 'vitest';

import type { ComputeHostKey } from '@/lib/api/compute';

import { coversHost } from './SshKeyFacts';

const key = (hosts: string[], marker: ComputeHostKey['marker'] = null): ComputeHostKey => ({
  hosts,
  type: 'ssh-ed25519',
  fingerprint: 'SHA256:machine',
  marker,
});

describe('coversHost', () => {
  it('matches a plain name on port 22 and the bracketed form on any other, as OpenSSH does', () => {
    expect(coversHost([key(['203.0.113.7'])], '203.0.113.7', 22)).toBe('yes');
    expect(coversHost([key(['Control.Example.org'])], 'control.example.org', 22)).toBe('yes');
    expect(coversHost([key(['203.0.113.7'])], '203.0.113.7', 2222)).toBe('no');
    expect(coversHost([key(['[203.0.113.7]:2222'])], '203.0.113.7', 2222)).toBe('yes');
    expect(coversHost([key(['[203.0.113.7]:2222'])], '203.0.113.7', 22)).toBe('no');
    expect(coversHost([key(['198.51.100.9', '203.0.113.7'])], '203.0.113.7', 22)).toBe('yes');
    expect(coversHost([], '203.0.113.7', 22)).toBe('no');
  });

  it('compares the name as given: setup runs OpenSSH, which does not check the IP address', () => {
    expect(coversHost([key(['203.0.113.7'])], 'control.example.org', 22)).toBe('no');
    expect(coversHost([key(['control.example.org'])], '203.0.113.7', 22)).toBe('no');
  });

  it('cannot tell for a hashed or wildcard name or a certificate authority', () => {
    expect(coversHost([key(['|1|c2FsdA==|aGFzaA=='])], '203.0.113.7', 22)).toBe('unknown');
    expect(coversHost([key(['203.0.113.*'])], '203.0.113.7', 22)).toBe('unknown');
    expect(coversHost([key(['!203.0.113.8', '*'])], '203.0.113.7', 22)).toBe('unknown');
    expect(coversHost([key(['*.example.org'], '@cert-authority')], 'a.example.org', 22)).toBe(
      'unknown',
    );
  });

  it('never counts a revoked key, and a plain match wins over an unknown one', () => {
    expect(coversHost([key(['203.0.113.7'], '@revoked')], '203.0.113.7', 22)).toBe('no');
    expect(coversHost([key(['*']), key(['203.0.113.7'])], '203.0.113.7', 22)).toBe('yes');
  });
});
