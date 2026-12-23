import { describe, expect, it } from 'vitest';
import { riseFor } from './roomUnderBox';

// A 404x685 phone: the box is 240px from the top of the pane, its controls 390px, and 170px are
// free under it.
const PHONE = { free: 170, boxOver: 240, rowOver: 390, risen: 0 };

describe('riseFor', () => {
  it('leaves the box where it is when the popup has the least it needs', () => {
    expect(riseFor({ ...PHONE, wanted: 400, least: 160 })).toBe(0);
    // A shorter popup that fits whole.
    expect(riseFor({ ...PHONE, wanted: 120, least: 302 })).toBe(0);
  });

  it('shows the popup whole once it has to rise', () => {
    expect(riseFor({ ...PHONE, wanted: 330, least: 302 })).toBe(160);
  });

  it('stops with the box at the top of the pane, and the popup scrolls', () => {
    expect(riseFor({ ...PHONE, wanted: 480, least: 302 })).toBe(240);
  });

  it('goes on in a shorter window until the popup has its least', () => {
    expect(riseFor({ ...PHONE, free: 10, wanted: 480, least: 302 })).toBe(292);
  });

  it('never takes the row of controls out of view', () => {
    expect(riseFor({ ...PHONE, free: -200, wanted: 480, least: 302 })).toBe(390);
  });

  it('rises further for a popup that grew, and does not go back for one that shrank', () => {
    expect(riseFor({ ...PHONE, wanted: 400, least: 302, risen: 160 })).toBe(230);
    expect(riseFor({ ...PHONE, wanted: 80, least: 302, risen: 160 })).toBe(160);
  });

  it('does not lower a box the reader has scrolled past the top', () => {
    expect(
      riseFor({ free: 400, boxOver: -60, rowOver: 90, risen: 0, wanted: 480, least: 420 }),
    ).toBe(20);
  });
});
