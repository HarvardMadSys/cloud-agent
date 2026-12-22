import { describe, expect, it } from 'vitest';
import { opensBelow } from './anchoredPopover';

describe('opensBelow', () => {
  it('opens below whenever what the popup needs fits there, though there is more room above', () => {
    expect(opensBelow({ below: 220, above: 600 }, 200, null)).toBe(true);
  });

  it('opens on the side with more room when it does not fit below', () => {
    expect(opensBelow({ below: 120, above: 600 }, 200, null)).toBe(false);
    expect(opensBelow({ below: 150, above: 90 }, 200, null)).toBe(true);
    // Equal room: below.
    expect(opensBelow({ below: 100, above: 100 }, 200, null)).toBe(true);
  });

  it('keeps an open popup on its side while that side still holds it', () => {
    // Above, and a search narrows its list to 80px, which would now fit below.
    expect(opensBelow({ below: 120, above: 600 }, 80, 'above')).toBe(false);
    // Below, and its list grows past the room there.
    expect(opensBelow({ below: 220, above: 180 }, 400, 'below')).toBe(true);
  });

  it('moves an open popup across once its side has less room than it needs and than the other', () => {
    expect(opensBelow({ below: 300, above: 60 }, 200, 'above')).toBe(true);
    expect(opensBelow({ below: 60, above: 300 }, 200, 'below')).toBe(false);
  });
});
