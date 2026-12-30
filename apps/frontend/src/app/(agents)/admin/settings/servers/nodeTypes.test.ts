import { describe, expect, it } from 'vitest';

import { namedNodeType, withNodeType, withoutNodeType } from './nodeTypes';

describe('the node type that parameters name', () => {
  it('is a text in the parameter for it', () => {
    expect(namedNodeType('{"phystype": "xl170", "lan": true}', 'phystype')).toBe('xl170');
    expect(namedNodeType('{"phystype": "xl170"}', 'node_type')).toBeNull();
    expect(namedNodeType('{"phystype": ""}', 'phystype')).toBeNull();
    expect(namedNodeType('{"phystype": 5}', 'phystype')).toBeNull();
  });

  it.each(['', '{"phystype": ', '["xl170"]', '"xl170"', 'null'])('is none in %j', (parameters) => {
    expect(namedNodeType(parameters, 'phystype')).toBeNull();
  });

  it('is put in beside the others', () => {
    const parameters = withNodeType('{"phystype": "xl170", "lan": true}', 'phystype', 'd430');
    expect(JSON.parse(parameters)).toEqual({ phystype: 'd430', lan: true });
    expect(JSON.parse(withNodeType('{}', 'phystype', 'd430'))).toEqual({ phystype: 'd430' });
  });

  it('is taken out alone', () => {
    expect(JSON.parse(withoutNodeType('{"phystype": "xl170", "lan": true}', 'phystype'))).toEqual({
      lan: true,
    });
    expect(withoutNodeType('{"phystype": "xl170"}', 'phystype')).toBe('{}');
  });
});
