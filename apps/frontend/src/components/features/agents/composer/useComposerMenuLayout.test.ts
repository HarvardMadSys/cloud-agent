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

  it('covers the composer with a panel that takes focus when neither side has room', () => {
    // A 390×480 window: 110px above the box, 20px below it.
    const style = composerMenuStyle(
      {
        top: 60,
        bottom: 472,
        anchorTop: 178,
        anchorBottom: 444,
        wanted: 2000,
      },
      { takesFocus: true },
    );
    expect(style).toEqual({ maxHeight: 412, top: '-118px', bottom: 'auto' });
  });

  // The command list never takes focus: the owner types `/` and goes on
  // typing in the box. Drawn over the box, it would cover the line with the
  // caret. A 414×600 touch screen: 105px above the box, 84px below it.
  it('keeps a list typed through beside the box, shorter, when neither side has room', () => {
    const room = { top: 69, bottom: 592, anchorTop: 182, anchorBottom: 500, wanted: 135 };
    expect(composerMenuStyle(room)).toEqual({ maxHeight: 105 });
    expect(composerMenuStyle(room, { takesFocus: true })).toEqual({
      maxHeight: 523,
      top: '-113px',
      bottom: 'auto',
    });
  });

  it('keeps a short panel above a box with room for all of it', () => {
    expect(
      composerMenuStyle({ top: 60, bottom: 472, anchorTop: 178, anchorBottom: 444, wanted: 96 }),
    ).toEqual({ maxHeight: 110 });
  });

  it('covers the composer with a short panel that takes focus and fits neither side', () => {
    expect(
      composerMenuStyle(
        { top: 60, bottom: 472, anchorTop: 120, anchorBottom: 444, wanted: 96 },
        { takesFocus: true },
      ),
    ).toEqual({ maxHeight: 412, top: '-60px', bottom: 'auto' });
  });
});
