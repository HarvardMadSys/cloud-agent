import postcss from 'postcss';
import { describe, expect, it } from 'vitest';
import config from '../../tailwind.config';
import {
  read,
  AA,
  blank,
  classExpressions,
  colorOf,
  compiled,
  contrast,
  hex,
  NON_TEXT,
  over,
  type Rgb,
  SCREEN,
  sources,
  splitClass,
  STYLESHEET,
  surfaces,
  type Theme,
  themeColor,
  THEMES,
} from './colorTestSupport';

/**
 * Fails on text or a placeholder in a gray under AA on its theme's surface, one class expression or
 * `@apply` at a time. Exempt are a list that paints its own fill against its theme (a code well,
 * the inverted button) and the marks `DECORATIVE` names.
 *
 * `text-muted` has little to spare on the light hover ground (4.6:1), so it takes no opacity. Text
 * is no smaller than 12px, but for the glyphs `SMALL` names and the home page's scaled pictures of
 * the product.
 */

const SURFACE: Record<Theme, Rgb> = {
  light: themeColor('light', 'surface'),
  dark: themeColor('dark', 'surface'),
};

/** The surfaces a field shows, and the grays a few fields fill themselves with. */
function fieldGrounds(theme: Theme): Rgb[] {
  const grounds = ['surface', 'surface-raised', 'surface-muted'].map((name) =>
    themeColor(theme, name),
  );
  return [...grounds, hex(config.theme.extend.colors.gray[theme === 'light' ? '50' : '950'])];
}

const PAIR = ['text-gray-400', 'dark:text-gray-500'];
/**
 * A fill dark enough for any light gray in light mode, or light enough for any dark gray in dark
 * mode. A translucent one leaves the ground as it was.
 */
const OWN_FILL: Record<Theme, RegExp> = {
  light: /^bg-(?:black|(?:gray|zinc)-(?:800|900|950))$/,
  dark: /^dark:bg-(?:white|crimson-light|(?!opacity-)[a-z]+-(?:50|100|200|300|400))$/,
};

/**
 * Marks hidden from assistive technology that add nothing to the text beside them (WCAG 1.4.3),
 * each named by its file and whole class list.
 */
const DECORATIVE = [
  {
    path: 'components/features/agents/sidebar/ArchivedTasksView.tsx',
    classes: 'mx-auto mb-4 h-7 w-7 text-gray-300 dark:text-gray-600',
    mark: "the empty archive's icon, above the heading that says so",
  },
];

function classLines(source: string, match: (classes: string[]) => boolean): number[] {
  const lines = classExpressions(source)
    .filter(({ classes }) => match(classes))
    .map(({ line }) => line);
  return [...new Set(lines)].sort((a, b) => a - b);
}

/** A match that needs two classes in one list, for the scanner's own tests. */
const pairedLines = (source: string) =>
  classLines(source, (classes) => PAIR.every((name) => classes.includes(name)));

/** The gray `name` sets at rest; null under a state such as `hover:`. */
function inkOf(name: string): { theme: Theme; color: Rgb; opacity: number } | null {
  const { variants, utility } = splitClass(name);
  const kept = variants.filter((part) => part !== 'placeholder' && !SCREEN.test(part)).join(':');
  const theme = kept === '' ? 'light' : kept === 'dark' ? 'dark' : null;
  const neutral = /^(?:text|placeholder)-((?:gray|zinc)-\d.*)$/.exec(utility)?.[1];
  const painted = theme && neutral ? colorOf(theme, neutral) : null;
  return theme && painted && { theme, ...painted };
}

function underAA(classes: string[], theme: Theme): boolean {
  if (classes.some((name) => OWN_FILL[theme].test(name))) return false;
  const ground = SURFACE[theme];
  return classes.some((name) => {
    const ink = inkOf(name);
    return ink?.theme === theme && contrast(over(ink.color, ink.opacity, ground), ground) < AA;
  });
}

const inLight = (classes: string[]) => underAA(classes, 'light');
const inDark = (classes: string[]) => underAA(classes, 'dark');

const lightLines = (source: string) => classLines(source, inLight);
const darkLines = (source: string) => classLines(source, inDark);

function appliedLines(css: string, match: (classes: string[]) => boolean): number[] {
  const code = css.replace(/\/\*[\s\S]*?\*\//g, blank);
  const lines = [...code.matchAll(/@apply\s([^;}]*)/g)]
    .filter((found) => match(found[1].split(/\s+/).filter(Boolean)))
    .map((found) => code.slice(0, found.index).split('\n').length);
  return [...new Set(lines)];
}

const isDecorative = (path: string, classes: string[]) =>
  DECORATIVE.some((mark) => mark.path === path && mark.classes === classes.join(' '));

function offenders(
  match: (classes: string[]) => boolean,
  exempt: (path: string, classes: string[]) => boolean = isDecorative,
): string[] {
  return sources(/\.(?:tsx?|css)$/).flatMap((path) => {
    const found = (classes: string[]) => match(classes) && !exempt(path, classes);
    const source = read(path);
    const lines = path.endsWith('.css') ? appliedLines(source, found) : classLines(source, found);
    return lines.map((line) => `${path}:${line}`);
  });
}

const FADED_MUTED = /^(?:placeholder-|text-)muted\/(?:\d+|\[[^\]]+\])$/;

const fadesMuted = (classes: string[]) =>
  classes.some((name) => FADED_MUTED.test(splitClass(name).utility));

function mutedGrounds(theme: Theme): Record<string, Rgb> {
  const grounds = surfaces(theme);
  // The composer's footer.
  grounds['surface-muted/60'] = over(grounds['surface-muted'], 0.6, grounds.surface);
  return grounds;
}

const LEAST_TEXT_PX = 12;

function textPx(name: string): number | null {
  const [, value, unit] =
    /^text-\[(\d*\.?\d+)(px|rem)\](?:\/(?:\d+|\[[^\]]+\]))?$/.exec(splitClass(name).utility) ?? [];
  if (value === undefined) return null;
  return Number(value) * (unit === 'rem' ? 16 : 1);
}

const underLeastSize = (classes: string[]) =>
  classes.some((name) => (textPx(name) ?? LEAST_TEXT_PX) < LEAST_TEXT_PX);

/**
 * Glyphs and keys in a box sized for them, each named by its file and the classes that place it.
 */
const SMALL = [
  {
    path: 'components/features/agents/sidebar/ConversationStatusIcon.tsx',
    classes: 'h-3.5 w-3.5 rounded-full text-[10px] font-bold text-status-warning',
    mark: "a sidebar row's review mark, a ! in a 14px circle, hidden from assistive technology",
  },
  {
    path: 'components/features/agents/conversation/ToolActivityDetails.tsx',
    classes: 'h-4 w-4 shrink-0 rounded-full border text-[10px]',
    mark: "a to-do item's status, a check or a dot in a 16px circle, hidden from assistive technology",
  },
  {
    path: 'components/features/agents/context/FileActivityRows.tsx',
    classes: 'w-3 shrink-0 text-[10px] text-muted transition-transform',
    mark: "a file row's disclosure chevron, hidden from assistive technology",
  },
  {
    path: 'components/features/agents/context/FileActivityRows.tsx',
    classes: 'text-[7px]',
    mark: "the colored dot beside a file's operation count, whose words only a screen reader gets",
  },
  {
    path: 'components/features/agents/job-detail/HeaderControls.tsx',
    classes: 'rounded bg-surface-muted px-1 text-[10px] text-muted',
    mark: "the Stop button's Esc key, hidden from assistive technology",
  },
];

const PICTURE_STYLES = ['components/features/landing/ProductDemo.module.css'];
const smallAllowed = (path: string, classes: string[]) =>
  PICTURE_STYLES.includes(path) ||
  SMALL.some(
    (small) =>
      small.path === path && small.classes.split(' ').every((name) => classes.includes(name)),
  );

function smallFontSizeLines(css: string): number[] {
  const lines: number[] = [];
  postcss.parse(css).walkDecls('font-size', (declaration) => {
    const [, value, unit] = /^(\d*\.?\d+)(px|rem)$/.exec(declaration.value.trim()) ?? [];
    if (value === undefined) return;
    const px = Number(value) * (unit === 'rem' ? 16 : 1);
    if (px < LEAST_TEXT_PX) lines.push(declaration.source?.start?.line ?? 0);
  });
  return lines;
}

describe('muted text contrast', () => {
  it('sets no text or placeholder in a gray under AA on white, whatever its dark half', () => {
    expect(offenders(inLight)).toEqual([]);
  });

  it('sets no dark-mode text or placeholder in a gray under AA on the dark surface', () => {
    expect(offenders(inDark)).toEqual([]);
  });

  it('finds a base text-gray-400 whatever its dark half, or with none', () => {
    const dash = '<span className="text-gray-400 dark:text-gray-600">—</span>';
    expect(pairedLines(dash)).toEqual([]);
    expect(lightLines(dash)).toEqual([1]);
    expect(lightLines("const base = 'text-gray-400';")).toEqual([1]);
    // Its variants are other classes, and a comment sets none.
    expect(
      lightLines("'hover:text-gray-400 dark:text-gray-400 group-hover:text-gray-400'"),
    ).toEqual([]);
    expect(lightLines("// It was 'text-gray-400'; use `text-muted`.")).toEqual([]);
  });

  it('finds a placeholder in text-gray-400, not one in text-muted', () => {
    const field =
      '<input className="text-gray-800 placeholder:text-gray-400 dark:placeholder:text-gray-500" />';
    expect(lightLines(field)).toEqual([1]);
    expect(lightLines("'placeholder:text-muted'")).toEqual([]);
    expect(lightLines("'dark:placeholder:text-gray-400'")).toEqual([]);
  });

  it('finds every gray lighter than 500, for text or a placeholder', () => {
    const lineNumber =
      '<span className="pr-4 text-right text-gray-300 dark:text-gray-600">1</span>';
    expect(lightLines(lineNumber)).toEqual([1]);
    for (const step of ['50', '100', '200', '300', '400']) {
      expect(lightLines(`'text-gray-${step}'`), step).toEqual([1]);
      expect(lightLines(`'placeholder:text-gray-${step}'`), step).toEqual([1]);
    }
    for (const step of ['500', '600', '700', '800', '900', '950']) {
      expect(lightLines(`'text-gray-${step} placeholder:text-gray-${step}'`), step).toEqual([]);
    }
  });

  it('leaves light ink to a dark fill of its own, not to a translucent or hovered one', () => {
    expect(lightLines("'bg-gray-950 p-3 font-mono text-xs text-gray-200'")).toEqual([]);
    expect(lightLines("'bg-gray-900/25 text-gray-300'")).toEqual([1]);
    expect(lightLines("'hover:bg-gray-900 text-gray-300'")).toEqual([1]);
  });

  it('finds a dark half under AA on the dark surface, beside the muted token or not', () => {
    expect(darkLines("'text-muted dark:text-gray-600'")).toEqual([1]);
    expect(darkLines("'placeholder:text-muted dark:placeholder:text-gray-500'")).toEqual([1]);
    for (const step of ['500', '600', '700', '800', '900', '950']) {
      expect(darkLines(`'dark:text-gray-${step}'`), step).toEqual([1]);
      expect(darkLines(`'dark:placeholder:text-gray-${step}'`), step).toEqual([1]);
    }
    for (const step of ['50', '100', '200', '300', '400']) {
      const half = `'dark:text-gray-${step} dark:placeholder:text-gray-${step}'`;
      expect(darkLines(half), step).toEqual([]);
    }
    expect(darkLines("'text-gray-600 dark:hover:text-gray-600'")).toEqual([]);
  });

  it('leaves dark ink to a light fill of its own in dark mode, not to a translucent one', () => {
    const button = "'bg-gray-900 text-white dark:bg-gray-100 dark:text-gray-900'";
    expect(darkLines(button)).toEqual([]);
    expect(darkLines("'dark:bg-crimson-light dark:text-gray-950'")).toEqual([]);
    // A translucent fill, or one only the pointer brings, leaves the ground dark.
    expect(darkLines("'dark:bg-white/5 dark:text-gray-600'")).toEqual([1]);
    expect(darkLines("'dark:hover:bg-white dark:text-gray-600'")).toEqual([1]);
  });

  it('finds a gray however the class spells it', () => {
    const light = [
      '!text-gray-400',
      'md:!text-gray-400',
      'max-md:text-gray-400',
      'min-[1101px]:text-gray-400',
      '[@media(pointer:coarse)]:text-gray-400',
      'text-zinc-400',
      'placeholder:text-zinc-300',
      'placeholder-gray-400',
      'sm:placeholder-zinc-400',
    ];
    for (const name of light) expect(lightLines(`'${name}'`), name).toEqual([1]);
    const dark = [
      'dark:!text-gray-600',
      'dark:md:text-gray-600',
      'md:dark:text-gray-600',
      'dark:text-zinc-500',
      'dark:placeholder:text-zinc-600',
      'dark:placeholder-gray-500',
    ];
    for (const name of dark) expect(darkLines(`'${name}'`), name).toEqual([1]);
    expect(lightLines("'text-xs text-zinc-500 dark:text-zinc-400'")).toEqual([]);
    expect(darkLines("'text-xs text-zinc-500 dark:text-zinc-400'")).toEqual([]);
    expect(lightLines("'md:hover:!text-gray-400 group-hover:text-zinc-400'")).toEqual([]);
  });

  it('fades a gray onto the ground by its opacity', () => {
    for (const name of [
      'text-gray-400/60',
      'text-gray-500/90',
      'text-gray-600/[0.5]',
      'placeholder:text-gray-700/[40%]',
    ]) {
      expect(lightLines(`'${name}'`), name).toEqual([1]);
    }
    expect(lightLines("'text-gray-600/90 text-gray-700/[0.8]'")).toEqual([]);
    expect(darkLines("'dark:text-gray-400/60'")).toEqual([1]);
    expect(darkLines("'dark:text-gray-400/90 dark:text-gray-300/60'")).toEqual([]);
  });

  it("reads a stylesheet's @apply as a class list, and its comments as none", () => {
    const css = [
      '.hint {',
      '  @apply text-xs text-gray-400;',
      '}',
      '/* It was @apply text-gray-400; */',
      '.dash { @apply text-muted dark:text-gray-600 !important; }',
    ].join('\n');
    expect(appliedLines(css, inLight)).toEqual([2]);
    expect(appliedLines(css, inDark)).toEqual([5]);
  });

  it('exempts only the decorative marks it names, each still in place and under AA', () => {
    for (const { path, classes, mark } of DECORATIVE) {
      const source = read(path);
      expect(
        classLines(source, (found) => found.join(' ') === classes),
        mark,
      ).toHaveLength(1);
      expect(lightLines(`'${classes}'`), mark).toEqual([1]);
    }
  });

  it('gives a placeholder with no class the muted ink, at AA on every field ground', async () => {
    const root = await compiled('placeholder:text-muted');
    for (const field of ['input', 'textarea']) {
      // The rules tie on specificity, so the last color set is the one a field shows; preflight's
      // comes first.
      const inks: string[] = [];
      root.walkRules((rule) => {
        if (!rule.selectors.includes(`${field}::placeholder`)) return;
        rule.walkDecls('color', (declaration) => {
          inks.push(declaration.value);
        });
      });
      expect(inks.at(-1), field).toBe('rgb(var(--ui-muted))');
    }
    for (const theme of THEMES) {
      const muted = themeColor(theme, 'muted');
      for (const ground of fieldGrounds(theme)) {
        expect(contrast(muted, ground), `${theme}, on ${ground}`).toBeGreaterThanOrEqual(AA);
      }
    }
  });

  it('reads the muted ink at AA on every surface it is set on, in both themes', () => {
    for (const theme of THEMES) {
      const muted = themeColor(theme, 'muted');
      for (const [name, ground] of Object.entries(mutedGrounds(theme))) {
        expect(contrast(muted, ground), `${theme}, on ${name}`).toBeGreaterThanOrEqual(AA);
      }
    }
  });

  it('reads the secondary ink at AA on every surface, between the foreground and the muted ink', () => {
    for (const theme of THEMES) {
      const [foreground, secondary, muted] = ['foreground', 'ink-secondary', 'muted'].map((name) =>
        themeColor(theme, name),
      );
      for (const [name, ground] of Object.entries(mutedGrounds(theme))) {
        const on = `${theme}, on ${name}`;
        expect(contrast(secondary, ground), on).toBeGreaterThanOrEqual(AA);
        expect(contrast(secondary, ground), on).toBeLessThan(contrast(foreground, ground));
        expect(contrast(secondary, ground), on).toBeGreaterThan(contrast(muted, ground));
      }
    }
  });

  it("sets each theme's secondary ink the same step from its foreground", () => {
    // How far the secondary ink is from the foreground towards the muted ink, in contrast on a log
    // scale. One step in the dark gray's channels moves it by 0.012.
    const step = (theme: Theme) => {
      const [foreground, secondary, muted] = ['foreground', 'ink-secondary', 'muted'].map((name) =>
        contrast(themeColor(theme, name), SURFACE[theme]),
      );
      return Math.log(foreground / secondary) / Math.log(foreground / muted);
    };
    expect(step('light')).toBeCloseTo(0.436, 3);
    expect(Math.abs(step('dark') - step('light'))).toBeLessThan(0.01);
  });

  it('sets the muted ink at full strength, since any opacity takes it under AA', () => {
    expect(offenders(fadesMuted)).toEqual([]);
    // The sidebar's timestamps.
    const light = themeColor('light', 'muted');
    const sidebar = themeColor('light', 'surface-muted');
    expect(contrast(over(light, 0.8, sidebar), sidebar)).toBeLessThan(AA);
    // The least fade, on the light hover ground.
    const hover = themeColor('light', 'surface-hover');
    expect(contrast(over(light, 0.95, hover), hover)).toBeLessThan(AA);
  });

  it('finds the muted ink faded however the class spells it', () => {
    for (const name of [
      'text-muted/80',
      'text-muted/[0.8]',
      '!text-muted/70',
      'dark:text-muted/90',
      'md:text-muted/[85%]',
      'placeholder:text-muted/60',
      'placeholder-muted/60',
    ]) {
      expect(classLines(`'${name}'`, fadesMuted), name).toEqual([1]);
    }
    expect(classLines("'text-muted border-muted/60 bg-muted/10'", fadesMuted)).toEqual([]);
    expect(classLines("'hover:text-muted placeholder:text-muted'", fadesMuted)).toEqual([]);
  });

  it('finds the pair in one class list spread over lines', () => {
    const call = [
      'const muted = cn(',
      "  'text-gray-400',",
      "  active && 'font-medium',",
      "  'dark:text-gray-500',",
      ');',
    ];
    expect(pairedLines(call.join('\n'))).toEqual([1]);
    const element = [
      '<span',
      '  className={`text-xs ${',
      "    active ? 'text-gray-400' : ''",
      '  } dark:text-gray-500`}',
      '/>',
    ];
    expect(pairedLines(element.join('\n'))).toEqual([2]);
    expect(pairedLines("<b className='text-gray-400 dark:text-gray-500' />")).toEqual([1]);
  });

  it('keeps two class lists on one line apart', () => {
    // A bracket inside a string is no bracket of the call around it.
    const elements =
      '<i className={cn(char === "(" && "font-mono", "text-gray-400")} /><b className={cn("dark:text-gray-500")} />';
    expect(pairedLines(elements)).toEqual([]);
    expect(pairedLines("const base = 'text-gray-400'; const dark = 'dark:text-gray-500';")).toEqual(
      [],
    );
  });

  it('reads whole classes in code only, not variants, comments or prose', () => {
    expect(pairedLines("'hover:text-gray-400 dark:text-gray-500'")).toEqual([]);
    expect(pairedLines("'text-gray-400 dark:hover:text-gray-500'")).toEqual([]);
    // A lone backtick in a comment opens no template literal.
    const commented = [
      "// It was 'text-gray-400 dark:text-gray-500'; use `text-muted.",
      "const base = 'text-gray-400';",
      "const dark = 'dark:text-gray-500';",
      'const label = `${base}`;',
    ];
    expect(pairedLines(commented.join('\n'))).toEqual([]);
    // A string that names cn( opens no call.
    const quoted = [
      "const hint = 'Join the classes with cn(';",
      "const base = 'text-gray-400';",
      "const dark = 'dark:text-gray-500';",
    ];
    expect(pairedLines(quoted.join('\n'))).toEqual([]);
  });
});

describe('secondary text size', () => {
  it('sets no text under 12px but the glyphs and pictures it names', () => {
    expect(offenders(underLeastSize, smallAllowed)).toEqual([]);
  });

  it('sets no font-size under 12px in a stylesheet but the pictures it names', () => {
    const found = sources(/\.css$/)
      .filter((path) => !PICTURE_STYLES.includes(path))
      .flatMap((path) => smallFontSizeLines(read(path)).map((line) => `${path}:${line}`));
    expect(found).toEqual([]);
  });

  it('reads a size in px or rem in any variant, and leaves em and named sizes alone', () => {
    for (const name of [
      'text-[11px]',
      'text-[10.5px]',
      '!text-[11px]',
      'md:text-[10px]',
      'group-hover:text-[11px]',
      'text-[0.6875rem]',
      'text-[11px]/4',
      'text-[11px]/[14px]',
    ]) {
      expect(classLines(`'${name}'`, underLeastSize), name).toEqual([1]);
    }
    for (const name of [
      'text-[12px]',
      'text-xs',
      'text-[0.75rem]',
      'text-[0.85em]',
      'text-[13px]',
      'text-[12px]/4',
    ]) {
      expect(classLines(`'${name}'`, underLeastSize), name).toEqual([]);
    }
    expect(appliedLines('.label { @apply text-[11px] uppercase; }', underLeastSize)).toEqual([1]);
    expect(smallFontSizeLines('.a { font-size: 11px; }\n.b { font-size: 0.9em; }')).toEqual([1]);
    expect(smallFontSizeLines('.a { font-size: 12px; }\n.b { font-size: 0.75rem; }')).toEqual([]);
  });

  it('allows only the glyphs it names, each still in place and under 12px', () => {
    for (const { path, classes, mark } of SMALL) {
      const source = read(path);
      const named = classes.split(' ');
      const lines = classLines(source, (found) => named.every((name) => found.includes(name)));
      expect(lines, mark).toHaveLength(1);
      expect(underLeastSize(named), mark).toBe(true);
    }
    expect(sources(/\.css$/)).toEqual(expect.arrayContaining(PICTURE_STYLES));
  });
});

/** At its faintest a live state's pulse still reads as a graphic on every ground it sits on. */
describe('a live state’s pulse', () => {
  /** The sidebar, a hovered row, the open row and the page. */
  const GROUNDS = ['surface-muted', 'surface-hover', 'surface-raised', 'surface'];

  function pulseDim(): number {
    const values: string[] = [];
    STYLESHEET.walkRules(':root', (rule) => {
      rule.walkDecls('--ui-pulse-dim', (declaration) => {
        values.push(declaration.value);
      });
    });
    return Number(values.at(-1));
  }

  it('fades only as far as --ui-pulse-dim', () => {
    const steps: string[] = [];
    STYLESHEET.walkAtRules('keyframes', (rule) => {
      if (rule.params === 'ui-pulse')
        rule.walkDecls('opacity', (step) => void steps.push(step.value));
    });
    expect(steps).toEqual(['var(--ui-pulse-dim)']);
  });

  it.each(['light', 'dark'] as const)(
    'keeps the %s theme’s blue at 3:1 at its faintest',
    (theme) => {
      const blue = themeColor(theme, 'status-info');
      for (const name of GROUNDS) {
        const ground = themeColor(theme, name);
        expect(contrast(over(blue, pulseDim(), ground), ground), name).toBeGreaterThanOrEqual(
          NON_TEXT,
        );
      }
    },
  );

  it('would not at half, as animate-pulse had it', () => {
    const sidebar = themeColor('light', 'surface-muted');
    const blue = themeColor('light', 'status-info');
    expect(contrast(over(blue, 0.5, sidebar), sidebar)).toBeLessThan(NON_TEXT);
  });
});
