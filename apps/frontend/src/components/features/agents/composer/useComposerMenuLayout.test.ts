import { describe, expect, it } from 'vitest';
import { composerMenuStyle } from './useComposerMenuLayout';

// Visible area 60–677 (8px inside a 685px window under a 52px header), the
// composer anchored at 202–443, as New task lays it out on a laptop.
const LAPTOP = { top: 60, bottom: 677, anchorTop: 202, anchorBottom: 443 };

describe('composerMenuStyle', () => {
  it('opens above the composer when the panel fits there', () => {
    expect(
      composerMenuStyle({ ...LAPTOP, anchorTop: 500, anchorBottom: 640, wanted: 300 }),
    ).toEqual({ maxHeight: 432 });
  });

  it('opens below when a tall list would not fit above', () => {
    expect(composerMenuStyle({ ...LAPTOP, wanted: 2000 })).toEqual({
      maxHeight: 226,
      top: 'calc(100% + 8px)',
      bottom: 'auto',
    });
  });

  it('covers the composer when neither side has room for a usable panel', () => {
    // A 390×480 window: 110px above the box, 20px below it.
    const style = composerMenuStyle({
      top: 60,
      bottom: 472,
      anchorTop: 178,
      anchorBottom: 444,
      wanted: 2000,
    });
    expect(style).toEqual({ maxHeight: 412, top: '-118px', bottom: 'auto' });
  });

  it('keeps a short panel above a box with room for all of it', () => {
    expect(
      composerMenuStyle({ top: 60, bottom: 472, anchorTop: 178, anchorBottom: 444, wanted: 96 }),
    ).toEqual({ maxHeight: 110 });
  });

  it('covers the composer when a short panel fits neither side', () => {
    expect(
      composerMenuStyle({ top: 60, bottom: 472, anchorTop: 120, anchorBottom: 444, wanted: 96 }),
    ).toEqual({ maxHeight: 412, top: '-60px', bottom: 'auto' });
  });
});
