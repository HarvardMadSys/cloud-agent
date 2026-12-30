import { describe, expect, it } from 'vitest';
import { contractErrors } from './contract';

const body = (value: unknown) => JSON.stringify(value);

describe('the contract check', () => {
  it('accepts a request the server accepts', () => {
    expect(
      contractErrors('PUT', '/v1/memories/settings', body({ repo: null, enabled: true })),
    ).toEqual([]);
    expect(contractErrors('GET', '/v1/memories?repo=acme%2Fapp')).toEqual([]);
  });

  it('prefers a literal segment over a parameter in the same place', () => {
    expect(
      contractErrors('PUT', '/v1/memories/settings', body({ repo: null, enabled: false })),
    ).toEqual([]);
    expect(contractErrors('PUT', '/v1/memories/amem_1', body({}))).toEqual([
      '/v1/memories/{memory_id} has no PUT',
    ]);
  });

  it('names each disagreement', () => {
    expect(contractErrors('GET', '/v1/memory')).toEqual([
      'no route in the contract matches /v1/memory',
    ]);
    expect(contractErrors('GET', '/v1/memories?scope=user')).toEqual([
      '/v1/memories takes no query parameter scope',
    ]);
    expect(
      contractErrors('PATCH', '/v1/memories/amem_1', body({ content: 'x', version: 3 })),
    ).toEqual([
      'body.repo is required',
      'body.expected_version is required',
      'body.version is not a field the server accepts',
    ]);
    expect(
      contractErrors('POST', '/v1/memories/amem_1/restore', body({ expected_version: '3' })),
    ).toEqual(['body.expected_version: expected integer, got string']);
    expect(contractErrors('POST', '/v1/memories')).toEqual(['/v1/memories requires a JSON body']);
    expect(contractErrors('GET', '/v1/memories/projects', body({}))).toEqual([
      'GET /v1/memories/projects takes no JSON body',
    ]);
  });
});
