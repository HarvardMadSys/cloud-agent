import { describe, expect, it } from 'vitest';
import { composerMenuStyle } from './useComposerMenuLayout';

// Visible area 8–677 (8px inside a 685px window), the composer anchored at
// 268–418, as New task lays it out on a laptop.
const LAPTOP = { top: 8, bottom: 677, anchorTop: 268, anchorBottom: 418 };
const BELOW = { top: 'calc(100% + 8px)', bottom: 'auto' };

describe('composerMenuStyle', () => {
  it('opens under the composer when the list fits there', () => {
    expect(composerMenuStyle({ ...LAPTOP, wanted: 135 })).toEqual({ maxHeight: 251, ...BELOW });
  });

  it('opens under it with 160px of room, though there is more above, and scrolls', () => {
    expect(
      composerMenuStyle({ top: 8, bottom: 892, anchorTop: 500, anchorBottom: 720, wanted: 600 }),
    ).toEqual({ maxHeight: 164, ...BELOW });
  });

  it('opens above a composer at the bottom of the window, as on a task page', () => {
    expect(
      composerMenuStyle({ top: 8, bottom: 892, anchorTop: 790, anchorBottom: 876, wanted: 135 }),
    ).toEqual({ maxHeight: 774 });
  });

  it('opens above when the list does not fit under the box and there is more room above', () => {
    expect(
      composerMenuStyle({ ...LAPTOP, anchorTop: 400, anchorBottom: 550, wanted: 300 }),
    ).toEqual({ maxHeight: 384 });
  });

  // The owner goes on typing in the box, so a list drawn over it would cover the caret. A 414×600
  // touch screen: 105px above the box, 84px below it.
  it('stays beside the box, shorter, when neither side has room for it', () => {
    expect(
      composerMenuStyle({ top: 69, bottom: 592, anchorTop: 182, anchorBottom: 500, wanted: 135 }),
    ).toEqual({ maxHeight: 105 });
  });

  it('opens under the box whatever the room, where the page makes it', () => {
    expect(
      composerMenuStyle({
        top: 69,
        bottom: 592,
        anchorTop: 182,
        anchorBottom: 500,
        wanted: 135,
        under: true,
      }),
    ).toEqual({ maxHeight: 84, ...BELOW });
  });

  it('opens under a box with more room there, however little', () => {
    expect(
      composerMenuStyle({ top: 60, bottom: 472, anchorTop: 120, anchorBottom: 344, wanted: 300 }),
    ).toEqual({ maxHeight: 120, ...BELOW });
  });
});
