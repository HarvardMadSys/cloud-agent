import { describe, expect, it } from 'vitest';
import { roomOver } from './NewTaskHeading';

// The room over New task's column: half of what the pane has left after the
// 48px kept over the column and the 14% kept under it, in whole pixels.
describe('roomOver', () => {
  it('shares what the pane has left, with more kept under the column than over it', () => {
    // 855 - 48 - 120 (14%) - 419 = 268 left.
    expect(roomOver(855, 419, 48)).toBe(134);
  });

  it('is a whole number of pixels when an odd number is left', () => {
    expect(roomOver(856, 419, 48)).toBe(134);
    expect(roomOver(640, 419, 24)).toBe(53);
    expect(Number.isInteger(roomOver(701, 333, 24))).toBe(true);
  });

  it('is none for a column that does not fit, which then starts at the top', () => {
    expect(roomOver(640, 900, 24)).toBe(0);
    expect(roomOver(300, 419, 24)).toBe(0);
  });

  it('keeps at least 32px under the column in a short pane', () => {
    // 14% of 200 is 28: 200 - 24 - 32 - 100 = 44 left.
    expect(roomOver(200, 100, 24)).toBe(22);
  });
});
