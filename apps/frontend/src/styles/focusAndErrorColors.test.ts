import { readFileSync } from 'node:fs';
import { join } from 'node:path';
import postcss, { type Root } from 'postcss';
import tailwindcss from 'tailwindcss';
import { describe, expect, it } from 'vitest';
import config from '../../tailwind.config';
import {
  AA,
  contrast,
  GLOBALS,
  hex,
  hueDistance,
  NON_TEXT,
  over,
  sources,
  splitClass,
  SRC,
  STYLESHEET,
  surfaces,
  themeColor,
  THEMES,
  withoutComments,
} from './colorTestSupport';
import { ERROR_SCALE } from './errorPalette';

/**
 * The accent is the brand's crimson and marks the primary action. The focus
 * ring, the current tab, links and errors used to share it, and the error red
 * (#B91C1C) sat beside it (#A51C30), so a ring, a link and an error read as
 * one thing. These keep them apart: focus is a blue ring at 3:1 on every
 * surface, a link is the foreground ink with an underline in the same ink, an
 * error is a vermilion at AA on every surface and away from the accent's hue,
 * and no focus or open state draws its ring, outline or border in anything but
 * the focus colour. `errorInkContrast.test.ts` reads every red ink the
 * components set against the ground they set it on.
 */

/** globals.css as the build compiles it, with `classes` used somewhere. */
async function compiled(classes: string): Promise<Root> {
  const content = [{ raw: `<p class="${classes}">`, extension: 'html' }];
  const result = await postcss([tailwindcss({ ...config, content })]).process(
    readFileSync(GLOBALS, 'utf8'),
    { from: GLOBALS },
  );
  return result.root;
}

/** The declarations of the rules whose selector is `selector`, `@apply` left as written. */
function declarations(root: Root, selector: string): Record<string, string> {
  const found: Record<string, string> = {};
  root.walkRules((rule) => {
    if (!rule.selectors.includes(selector)) return;
    rule.walkDecls((declaration) => {
      found[declaration.prop] = declaration.value;
    });
  });
  return found;
}

/** A ring, outline or border colour focus may take: the focus token, or no colour of its own. */
const INDICATOR_COLOR = /^(?:focus|transparent|current|border(?:-strong|-control)?(?:\/\S+)?)$/;
/** What follows `ring-`, `outline-` or `border-` when it sets a width, a style or an offset. */
const NOT_A_COLOR =
  /^(?:\d+|inset|none|solid|dashed|dotted|double|hidden|collapse|separate|(?:offset|spacing)-.+|[xytrblse](?:-\d+)?|\[(?:length:)?\d*\.?\d+(?:px|rem|em)?\])$/;
/** A variant that applies while something has focus. */
const FOCUS = /focus/;
/** A variant that applies while a menu or disclosure is open. */
const OPEN = /expanded|(?:^|[-=[])open\b/;
/**
 * A neutral an open trigger may be drawn in as well, as a pane toggle shows
 * itself pressed: an open state marks a choice, which needs no focus colour,
 * but takes no hue of its own either.
 */
const NEUTRAL = /^(?:(?:gray|zinc)-\d+|white|black|foreground)(?:\/\S+)?$/;
/** The class list a ternary on an open or expanded flag gives its open state. */
const OPEN_BRANCH = /\b\w*(?:[oO]pen|[eE]xpanded)\s*\?\s*(['"`])((?:(?!\1)[^\\]|\\.)*)\1/g;

/** The colour a ring, outline or border utility sets, or null if it sets none. */
function indicatorColor(utility: string): string | null {
  const found = /^-?(?:ring|outline|border)-(.+)$/.exec(utility);
  if (!found || NOT_A_COLOR.test(found[1])) return null;
  // `border-t-red-500` colours one side.
  return found[1].replace(/^[xytrblse]-(?=\D)/, '');
}

/** Whether `utility`, drawn while focused, is a ring, outline or border in another colour. */
function strayIndicator(utility: string): boolean {
  const color = indicatorColor(utility);
  return color !== null && !INDICATOR_COLOR.test(color);
}

/** Whether `utility`, drawn while open, is a ring, outline or border in a hue. */
function strayOpenIndicator(utility: string): boolean {
  const color = indicatorColor(utility);
  return color !== null && !INDICATOR_COLOR.test(color) && !NEUTRAL.test(color);
}

/**
 * Whether the class `name` marks focus or an open state in a colour other
 * than the focus token, or lights a focused group or peer in the accent.
 */
function strayFocusClass(name: string): boolean {
  const { variants, utility } = splitClass(name);
  if (variants.some((variant) => FOCUS.test(variant))) {
    if (strayIndicator(utility)) return true;
  } else if (variants.some((variant) => OPEN.test(variant)) && strayOpenIndicator(utility)) {
    return true;
  }
  const groupFocus = variants.some((variant) => /^(?:group|peer)-focus/.test(variant));
  return groupFocus && /^bg-(?:crimson|accent)\b/.test(utility);
}

/** The classes in `source` that draw focus or an open state in another colour. */
function strayFocusClasses(source: string): string[] {
  const code = withoutComments(source);
  const stray = code.split(/[\s'"`]+/).filter(strayFocusClass);
  for (const [, , branch] of code.matchAll(OPEN_BRANCH)) {
    const classes = branch.split(/\s+/);
    stray.push(...classes.filter((name) => strayOpenIndicator(splitClass(name).utility)));
  }
  return stray;
}

/** A colour a stylesheet value names: a theme variable, or a literal colour. */
const VALUE_COLOR = /var\(--ui-([\w-]+)\)|#[\da-f]{3,8}\b|\b(?:rgba?|hsla?)\(\s*\d/gi;
/** Theme variables a focus or open style may draw with: focus, the borders and the shadows. */
const ALLOWED_VARIABLE = /^(?:focus|border(?:-strong|-control)?|shadow-[\w-]+|highlight)$/;

/** The other colours a focus or open rule draws its outline, border or shadow in. */
function strayRuleColors(rule: postcss.Rule): string[] {
  const stray: string[] = [];
  rule.each((node) => {
    if (node.type === 'decl' && /^(?:outline|border|box-shadow|--tw-ring)/.test(node.prop)) {
      for (const [color, variable] of node.value.matchAll(VALUE_COLOR)) {
        if (!variable || !ALLOWED_VARIABLE.test(variable)) stray.push(`${node.prop}: ${color}`);
      }
    }
    if (node.type === 'atrule' && node.name === 'apply') {
      stray.push(...node.params.split(/\s+/).filter(strayIndicator));
    }
  });
  return stray;
}

/**
 * Admin pages still drawn with focus or open-state colours of their own:
 * their own changes were in flight when the ring went blue. The list only
 * shrinks.
 */
const ADMIN_PENDING = [
  'app/(agents)/admin/hosts/AddComputeServer.tsx',
  'app/(agents)/admin/hosts/CapacityChart.tsx',
  'app/(agents)/admin/measurements/MeasurementControlPanel.tsx',
  'app/(agents)/admin/measurements/SamplesPanel.tsx',
  'app/(agents)/admin/runs/AllRuns.tsx',
  'app/(agents)/admin/settings/SandboxArchiveSettings.tsx',
  'app/(agents)/admin/settings/SettingsSectionNav.tsx',
  'app/(agents)/admin/usage/Ranking.tsx',
  'app/(agents)/admin/usage/page.tsx',
];

describe('focus and error colours', () => {
  it('draws the focus ring at 3:1 or more on every surface, in both themes', () => {
    for (const theme of THEMES) {
      const focus = themeColor(theme, 'focus');
      for (const [name, ground] of Object.entries(surfaces(theme))) {
        expect(contrast(focus, ground), `${theme}, on ${name}`).toBeGreaterThanOrEqual(NON_TEXT);
      }
    }
  });

  it("keeps the focus ring out of the accent's hue", () => {
    for (const theme of THEMES) {
      const apart = hueDistance(themeColor(theme, 'focus'), themeColor(theme, 'accent'));
      expect(apart, theme).toBeGreaterThan(90);
    }
  });

  it('reads the error colour at AA on every surface and on its own tint, in both themes', () => {
    for (const theme of THEMES) {
      const error = themeColor(theme, 'status-error');
      const grounds = {
        ...surfaces(theme),
        // A notice's ground: red-50 in light, red-500 at 10% over the surface in dark.
        tint:
          theme === 'light'
            ? hex(ERROR_SCALE[50])
            : over(hex(ERROR_SCALE[500]), 0.1, themeColor('dark', 'surface')),
      };
      for (const [name, ground] of Object.entries(grounds)) {
        expect(contrast(error, ground), `${theme}, on ${name}`).toBeGreaterThanOrEqual(AA);
      }
    }
  });

  it("sets the error colour apart from the accent's hue", () => {
    for (const theme of THEMES) {
      const apart = hueDistance(themeColor(theme, 'status-error'), themeColor(theme, 'accent'));
      expect(apart, theme).toBeGreaterThanOrEqual(12);
    }
    // The red it replaces sat 7.5 degrees from the accent.
    expect(hueDistance(hex('#B91C1C'), themeColor('light', 'accent'))).toBeLessThan(12);
  });

  it("makes Tailwind's red the error scale, which the error token is drawn from", () => {
    expect(config.theme.extend.colors.red).toBe(ERROR_SCALE);
    expect(themeColor('light', 'status-error')).toEqual(hex(ERROR_SCALE[700]));
    expect(themeColor('dark', 'status-error')).toEqual(hex(ERROR_SCALE[400]));
  });

  it('marks the current tab in the foreground ink over a rule in the accent', async () => {
    const tab = declarations(await compiled('ui-tab'), ".ui-tab[aria-selected='true']");
    expect(tab['border-color']).toMatch(/--ui-accent/);
    expect(tab.color).toMatch(/--ui-foreground/);
  });

  it('underlines a link in its own ink, at 3:1 or more on every surface, thicker under the pointer', async () => {
    const root = await compiled('ui-link');
    const link = declarations(root, '.ui-link');
    expect(link.color).toMatch(/--ui-foreground/);
    expect(link['text-decoration-line']).toBe('underline');
    // The underline is the only mark a link has, so it takes the text's colour.
    expect(link['text-decoration-color']).toBe('currentColor');
    expect(link['text-decoration-thickness']).toBe('1px');
    expect(declarations(root, '.ui-link:hover')).toEqual({ 'text-decoration-thickness': '2px' });
    for (const theme of THEMES) {
      const ink = themeColor(theme, 'foreground');
      for (const [name, ground] of Object.entries(surfaces(theme))) {
        expect(contrast(ink, ground), `${theme}, on ${name}`).toBeGreaterThanOrEqual(NON_TEXT);
      }
    }
  });

  it('rings a focused field and the prompt box at 2px in the focus colour', () => {
    for (const selector of [
      '.ui-input:focus-visible',
      '.account-form .ui-input:focus-visible',
      '.ui-composer:focus-within',
      ".ui-select[aria-expanded='true']",
    ]) {
      const found = declarations(STYLESHEET, selector);
      STYLESHEET.walkRules((rule) => {
        if (!rule.selectors.includes(selector)) return;
        rule.walkAtRules('apply', (apply) => {
          if (/\bborder-focus\b/.test(apply.params)) found['border-color'] = 'rgb(var(--ui-focus))';
        });
      });
      // A 1px border and a 1px shadow beside it, both solid.
      expect(found['border-color'], selector).toBe('rgb(var(--ui-focus))');
      expect(found['box-shadow'], selector).toMatch(/^0 0 0 1px rgb\(var\(--ui-focus\)\)/);
    }
  });

  it('marks files held over the prompt box without touching its border or focus ring', () => {
    const dropping = declarations(STYLESHEET, '.ui-composer-dropping');
    expect(Object.keys(dropping).sort()).toEqual(['outline', 'outline-offset']);
    expect(dropping.outline).toMatch(/dashed rgb\(var\(--ui-border-strong\)\)/);
  });

  it('draws focus and open states in the stylesheet only with the focus colour', () => {
    const stray: string[] = [];
    STYLESHEET.walkRules((rule) => {
      if (!/:focus|aria-expanded|\[open\]|data-state/.test(rule.selector)) return;
      stray.push(...strayRuleColors(rule).map((color) => `${rule.selector} { ${color} }`));
    });
    expect(stray).toEqual([]);
  });

  it('draws focus and open states in components only with the focus colour', () => {
    const stray = new Map<string, string[]>();
    for (const path of sources()) {
      const found = strayFocusClasses(readFileSync(join(SRC, path), 'utf8'));
      if (found.length) stray.set(path, found);
    }
    const outsideAdmin = [...stray].filter(([path]) => !ADMIN_PENDING.includes(path));
    expect(Object.fromEntries(outsideAdmin)).toEqual({});
    // Each admin page listed still needs its place; a fixed one leaves the list.
    expect(ADMIN_PENDING.filter((path) => !stray.has(path))).toEqual([]);
  });

  it('finds a focus or open state in another colour however the class spells it', () => {
    for (const name of [
      'focus-visible:outline-crimson',
      'focus:ring-crimson/20',
      'focus-within:border-accent/50',
      'dark:focus-visible:ring-crimson-light',
      'focus-visible:ring-accent',
      'focus-visible:ring-blue-500',
      'focus:ring-gray-400',
      'focus-visible:ring-[#A51C30]',
      'focus-visible:ring-[rgb(var(--ui-accent))]',
      'focus:border-t-accent',
      'focus-visible:ring-focus/40',
      'aria-expanded:border-accent',
      'data-[state=open]:ring-crimson',
      'group-focus-visible:bg-crimson',
      'peer-focus-visible:ring-crimson',
    ]) {
      expect(strayFocusClasses(`'${name}'`), name).toEqual([name]);
    }
    expect(strayFocusClasses("open ? 'border-accent/50' : 'border-border'")).toEqual([
      'border-accent/50',
    ]);
    for (const name of [
      'focus-visible:outline-focus',
      'focus-visible:ring-2 focus-visible:ring-inset focus-visible:ring-offset-2',
      'focus-visible:outline focus-visible:outline-2 focus-visible:-outline-offset-2',
      'focus:border-transparent focus:border-border-strong focus-within:ring-[3px]',
      'focus:bg-accent-subtle',
      'ring-accent/30 border-accent',
    ]) {
      expect(strayFocusClasses(`'${name}'`), name).toEqual([]);
    }
    for (const open of [
      "open ? 'border-focus ring-1 ring-focus' : 'border-border'",
      "expanded ? 'border-gray-300 dark:border-white/20' : 'border-transparent'",
      'aria-expanded:border-gray-900',
    ]) {
      expect(strayFocusClasses(open), open).toEqual([]);
    }
  });
});
