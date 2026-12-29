import { describe, expect, it } from 'vitest';
import { read, sources, withoutComments } from './colorTestSupport';

/**
 * Colours are written in `src/design` alone (its README says where): elsewhere a page names a token
 * or takes a class from one of the lists in `design/colors`. Greys are not looked at.
 */

const HUES =
  'red|orange|amber|yellow|lime|green|emerald|teal|cyan|sky|blue|indigo|violet|purple|fuchsia|pink|rose|slate';
/** A Tailwind colour by its number, such as `bg-sky-400`, or `theme(colors.rose.500)`. */
const PALETTE_CLASS = new RegExp(`-(?:${HUES})-\\d{2,3}\\b|\\bcolors\\.(?:${HUES})\\b`);
/** The brand by its name in Tailwind; a page takes `accent`. */
const BRAND = /-crimson\b/;
/**
 * A colour by its value. Black and white with an opacity are shades of what lies under them. A
 * named colour, such as the `black` of a mask, is not looked at.
 */
const VALUE =
  /(?<![\w&/-])#(?:[\da-f]{8}|[\da-f]{6}|[\da-f]{3,4})(?![\w-])|(?<![a-z])(?:rgba?|hsla?|hwb|(?:ok)?lab|(?:ok)?lch)\(\s*(?!(?:0[ ,]+0[ ,]+0|255[ ,]+255[ ,]+255)\s*[,/])\d/i;

/** Drawings, whose colours are the picture's own. */
const PICTURES = [
  'components/features/agents/SubscriptionMark.tsx',
  'components/features/agents/composer/nimbo/',
  'components/features/landing/ProductWindowParts.tsx',
  'components/features/profile/AvatarGuide.tsx',
  'components/features/profile/AvatarImage.tsx',
  'components/features/settings/IntegrationsView.tsx',
  // The browser's own bars, read before any stylesheet; `lib/theme.test.ts` keeps them equal.
  'lib/theme.ts',
];

/** Still to move here. The list only shrinks. */
const PENDING: string[] = [
  'app/(agents)/admin/hosts/serverDials.module.css',
  'app/(agents)/admin/overview/LeasesEnding.tsx',
  'app/(agents)/admin/sandboxes/sandboxMap.module.css',
  'components/features/agents/context/ContextEvents.tsx',
  'components/features/agents/context/dashboard/TrendLegend.tsx',
  'components/features/agents/context/dashboard/TrendMarks.tsx',
  'components/features/agents/context/dashboard/timingModel.ts',
  'components/features/agents/conversation/SubagentConversation.tsx',
  'components/features/agents/conversation/SubagentPane.tsx',
  'components/features/agents/conversation/steps/SubagentStep.tsx',
  'components/features/agents/sidebar/ArchiveProjectSection.tsx',
  'components/features/agents/trajectory/SteerBadge.tsx',
  'components/features/agents/trajectory/TrajectorySection.tsx',
  'components/features/agents/trajectory/TrajectoryStepRow.tsx',
  'components/features/landing/ProductDemo.module.css',
];

const isColour = (code: string) => [PALETTE_CLASS, BRAND, VALUE].some((each) => each.test(code));
const writesColour = (path: string) => {
  const code = withoutComments(read(path));
  return isColour(code);
};

describe('the one home of colours', () => {
  it('finds no colour written outside src/design', () => {
    const paths = [...sources(), ...sources(/\.css$/)].filter(
      (path) => !path.startsWith('design/'),
    );
    expect(paths.length).toBeGreaterThan(300);
    const found = paths.filter(
      (path) => !PICTURES.some((picture) => path.startsWith(picture)) && writesColour(path),
    );
    expect(
      found.sort(),
      'Name a token, or add the colour to src/design (README.md says where).',
    ).toEqual([...PENDING].sort());
  });

  it('still needs each of its exceptions', () => {
    for (const picture of PICTURES) {
      const paths = sources().filter((path) => path.startsWith(picture));
      expect(paths.some(writesColour), picture).toBe(true);
    }
  });

  it('knows a colour when it sees one', () => {
    for (const line of [
      "'bg-sky-400'",
      'theme(colors.rose.500)',
      '#d97706',
      'rgb(147 51 234)',
      '#fff}',
      'shadow-[0_4px_20px_rgba(15,23,42,0.08)]',
      'bg-crimson',
      'oklab(0.5 0 0)',
      'rgb(0 0 0)',
    ]) {
      expect(isColour(line), line).toBe(true);
    }
    for (const line of [
      "'bg-status-info'",
      "'text-gray-500'",
      'rgb(var(--ui-accent))',
      'rgb(0 0 0 / 0.1)',
      '&#160;',
      'rgba(0,0,0,0.2)',
      'linear-gradient(black, transparent)',
    ]) {
      expect(isColour(line), line).toBe(false);
    }
  });
});
