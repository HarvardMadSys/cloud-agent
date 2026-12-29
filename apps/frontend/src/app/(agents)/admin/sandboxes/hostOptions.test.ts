import { describe, expect, it } from 'vitest';
import { hostOptions } from './sandboxListFilters';

describe('hostOptions', () => {
  it('names hosts by server, sorted by name, with the id where two share a name', () => {
    const servers = new Map([
      ['compute-b', { name: 'pot', allocationId: 'a1' }],
      ['compute-c', { name: 'pot', allocationId: 'a1' }],
      ['compute-a', { name: 'kettle', allocationId: 'a2' }],
    ]);
    expect(hostOptions(['compute-a', 'compute-b', 'compute-c', 'lonely'], servers, 'gone')).toEqual(
      [
        { value: 'gone', label: 'gone' },
        { value: 'compute-a', label: 'kettle' },
        { value: 'lonely', label: 'lonely' },
        { value: 'compute-b', label: 'pot (compute-b)' },
        { value: 'compute-c', label: 'pot (compute-c)' },
      ],
    );
  });
});
