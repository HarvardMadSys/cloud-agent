import { describe, expect, it } from 'vitest';
import { read, sources } from './colorTestSupport';

/**
 * Fails when a movement is built by hand from what `lib` has for it: a fade, a slide, the copy of
 * something that left, a look at the page before React changes it, or a measurement.
 */

const RULES: { name: string; use: string; pattern: RegExp; allowed: Record<string, string> }[] = [
  {
    name: 'a fade',
    use: 'playFadeIn, playExit or, for a copy, exitCopy',
    // An animation of anything but a place or a size, or whose frames are written elsewhere.
    pattern:
      /\.animate(?:\?\.)?\((?!\s*\[\s*\{\s*(?:transform|translate|width|height):)|\.animate(?:\?\.)?\(\s*\[(?:[^\[\]]|\[[^\]]*\])*\bopacity\b/,
    allowed: {
      'lib/fade.ts': 'the fades',
      'lib/slide.ts': 'the slide',
      'app/(agents)/admin/settings/SubjectGroups.tsx': 'a tint that leaves the row it marks',
      'app/(agents)/pageEntrance.ts': 'a page starts half opaque and moves with its fade',
    },
  },
  {
    name: 'a slide',
    use: 'playSlide or playSlideAcross',
    pattern: /\.animate(?:\?\.)?\(\s*\[\s*\{\s*(?:transform|translate):/,
    allowed: {
      'lib/slide.ts': 'the slides',
      'components/ui/travellingPill.tsx': 'three parts that stay where they end, and a width',
      'components/features/agents/job-detail/ComposerMorph.tsx':
        'the edge of the box ends off its place',
      'components/features/agents/context/dashboard/trendCamera.ts': 'a camera, which also scales',
      'components/features/agents/composer/nimbo/peek.ts': 'Nimbo goes to a panel and back',
      'components/features/agents/composer/nimbo/play.ts': 'Nimbo drifts back at its own pace',
      'components/features/agents/composer/nimbo/tricks.ts': 'what Nimbo does',
    },
  },
  {
    name: 'a look at the page before a commit',
    use: 'AroundChange',
    pattern: /\bgetSnapshotBeforeUpdate\(/,
    allowed: {
      'lib/aroundChange.tsx': 'AroundChange',
      'lib/glide.ts': 'GlideOnChange, which also asks whether the reader is watching',
      'components/features/agents/trajectory/MovingList.tsx': 'also notes a press, before it folds',
    },
  },
  {
    name: 'a search for what scrolls an element',
    use: 'scrollerOf',
    pattern: /\boverflowY === '(?:auto|scroll)'/,
    allowed: { 'lib/geometry.ts': 'scrollerOf' },
  },
  {
    name: 'a sum of offsets',
    use: 'placeIn',
    pattern: /\b(\w+) = \1\.offsetParent\b/,
    allowed: { 'lib/geometry.ts': 'placeIn' },
  },
  {
    name: 'a reading of a transform',
    use: 'translationOf',
    pattern: /\bnew DOMMatrix/,
    allowed: { 'lib/geometry.ts': 'translationOf' },
  },
  {
    name: 'a search for an open menu',
    use: 'menuOpenIn',
    pattern: /\[aria-haspopup\]\[aria-expanded="true"\]/,
    allowed: { 'lib/geometry.ts': 'menuOpenIn' },
  },
  {
    name: 'a search for the copy an element is in',
    use: 'inInertCopy',
    pattern: /\bclosest\((?:'|`)\[data-exit-ghost\]/,
    allowed: {},
  },
];

describe('motion made by hand', () => {
  const files = sources().map((path) => [path, read(path)] as const);

  it.each(RULES)('has no $name outside its one home', ({ use, pattern, allowed }) => {
    expect(files.length).toBeGreaterThan(100);
    const found = files.filter(([, text]) => pattern.test(text)).map(([path]) => path);
    expect(found.sort(), `Use ${use}`).toEqual(Object.keys(allowed).sort());
  });

  it.each([
    ['el.animate([{ opacity: 0 }, { opacity: 1 }], 150)', true],
    ['el.animate?.([{ opacity: 0 }], 150)', true],
    ['el.animate(frames, 150)', true],
    ['el.animate([{ transform: from[0] }, { transform: to, opacity: 0 }], 150)', true],
    ['el.animate([{ transform: a }, { transform: b }], 150)', false],
    ['el.animate([\n  {\n    transform: a,\n  },\n], 150)', false],
  ])('knows a fade by its frames: %s', (text, expected) => {
    expect(RULES[0]!.pattern.test(text)).toBe(expected);
  });

  it('places and removes every copy with the same two functions', () => {
    const copying = files.filter(([, text]) => /\binertCopy\(/.test(text));
    expect(copying.length).toBeGreaterThan(3);
    for (const [path, text] of copying) {
      expect(text, `${path}: use placeCopy`).toMatch(/\bplaceCopy\(/);
      expect(text, `${path}: use exitCopy`).toMatch(/\bexitCopy\(/);
    }
  });
});
