import { readdirSync, readFileSync, statSync } from 'node:fs';
import { dirname, join, relative, resolve } from 'node:path';
import postcss from 'postcss';
import resolveConfig from 'tailwindcss/resolveConfig';
import ts from 'typescript';
import { describe, expect, it } from 'vitest';
import config from '../../tailwind.config';
import {
  UI_DURATION_ENTER_MS,
  UI_DURATION_EXIT_MS,
  UI_DURATION_FAST_MS,
  UI_DURATION_GENTLE_MS,
  UI_DURATION_SMOOTH_MS,
  UI_DURATION_SNAPPY_MS,
  UI_EASE,
  UI_SPRING_GENTLE,
  UI_SPRING_SMOOTH,
  UI_SPRING_SNAPPY,
  UI_SHIFT_LG_PX,
  UI_SHIFT_SM_PX,
  UI_STAGGER_MS,
} from '@/lib/motion';

/**
 * Motion takes the tokens in globals.css and nothing else. A hover or a press
 * takes `--ui-duration-fast` (160ms), something arriving `--ui-duration-enter`
 * (240ms), something leaving `--ui-duration-exit` (170ms, about 30% shorter),
 * all on `--ui-ease`. A transform takes a spring instead: `snappy` (260ms, a
 * control answering a press), `smooth` (360ms, a surface arriving) or `gentle`
 * (560ms, an agent's state changing), each a `--ui-duration-*` with the
 * `--ui-spring-*` of the same name. When every control picks its own 0.15s, 0.2s or 0.3s and
 * its own curve, nothing about writing one more warns you; the app just stops
 * moving as one thing.
 *
 * So this reads every stylesheet and every component and fails on a duration
 * or an easing that is not a token: in a `transition` or `animation`
 * declaration or a custom property, in an `@apply`, in a Tailwind class
 * (`duration-*`, `ease-*`, `animate-[...]`, an arbitrary `[transition:...]`,
 * or one finished in script, `duration-${...}`), in a style set from script,
 * and in a script's Web Animation, whose duration and easing come from
 * lib/motion.ts. The repository has no stylelint, and one check over both the
 * CSS and the class lists is simpler than two linters.
 *
 * Classes are read where they are classes: a `className` (or another prop or
 * name that ends in Class, Classes or ClassName), the arguments of `cn`,
 * `clsx` or `twMerge`, and the constants and functions those name, in their
 * own file or the one they are imported from. A word such as "ease-of-use" in
 * a sentence is not a class.
 *
 * A looping animation, such as a spinner or a pulse, is an indicator with a
 * rhythm of its own, not a transition, and keeps its timing. So do the few
 * motions paced with something else on purpose, which `PACED_RULES` and
 * `PACED_CLASSES` name with the reason.
 */

const SRC = resolve(__dirname, '..');
const GLOBALS = join(SRC, 'styles/globals.css');
const MOTION_MODULE = join(SRC, 'lib/motion.ts');

/** The token definitions, in globals.css, and their copies for script. */
const TOKENS: Record<string, string> = {
  '--ui-duration-fast': `${UI_DURATION_FAST_MS}ms`,
  '--ui-duration-enter': `${UI_DURATION_ENTER_MS}ms`,
  '--ui-duration-exit': `${UI_DURATION_EXIT_MS}ms`,
  '--ui-ease': UI_EASE,
  '--ui-duration-snappy': `${UI_DURATION_SNAPPY_MS}ms`,
  '--ui-duration-smooth': `${UI_DURATION_SMOOTH_MS}ms`,
  '--ui-duration-gentle': `${UI_DURATION_GENTLE_MS}ms`,
  '--ui-spring-snappy': UI_SPRING_SNAPPY,
  '--ui-spring-smooth': UI_SPRING_SMOOTH,
  '--ui-spring-gentle': UI_SPRING_GENTLE,
  '--ui-shift-sm': `${UI_SHIFT_SM_PX}px`,
  '--ui-shift-lg': `${UI_SHIFT_LG_PX}px`,
  '--ui-stagger': `${UI_STAGGER_MS}ms`,
};

/** The easings a script may name: the one curve and the springs. */
const EASING_NAMES = new Set([
  'UI_EASE',
  'UI_SPRING_SNAPPY',
  'UI_SPRING_SMOOTH',
  'UI_SPRING_GENTLE',
]);

const TOKEN_USE =
  /var\(\s*--ui-(?:duration-(?:fast|enter|exit|snappy|smooth|gentle)|ease|stagger|spring-(?:snappy|smooth|gentle))\s*\)/g;

/** The token names Tailwind is given (`duration-enter`), from its config. */
const TAILWIND_NAMES = {
  duration: new Set(Object.keys(config.theme?.extend?.transitionDuration ?? {})),
  ease: new Set(Object.keys(config.theme?.extend?.transitionTimingFunction ?? {})),
};
TAILWIND_NAMES.duration.delete('DEFAULT');
TAILWIND_NAMES.ease.delete('DEFAULT');

const THEME = resolveConfig(config).theme;
const ANIMATIONS = THEME.animation as Record<string, string>;

/**
 * The names Tailwind makes a class of (`duration-200`, `ease-out`), its own
 * and the tokens'. Any other `duration-*` makes no CSS, so it moves nothing.
 */
const TAILWIND_UTILITIES = {
  duration: new Set(Object.keys(THEME.transitionDuration as Record<string, string>)),
  ease: new Set(Object.keys(THEME.transitionTimingFunction as Record<string, string>)),
};
TAILWIND_UTILITIES.duration.delete('DEFAULT');
TAILWIND_UTILITIES.ease.delete('DEFAULT');

/** Tailwind's named animations that loop (`spin`, `pulse`), and `none`. */
const LOOPING_ANIMATIONS = new Set(
  Object.entries(ANIMATIONS)
    .filter(([, value]) => value === 'none' || /\binfinite\b/.test(value))
    .map(([name]) => name),
);

const DEMO = 'components/features/landing';

/**
 * Stylesheet rules paced with something other than the interface. A rule is
 * exempt when each of its selectors, nesting included, is one `selectors`
 * names or uses only the classes the `drawnBy` components draw and `classes`.
 */
const PACED_RULES: {
  file: string;
  drawnBy: string[];
  classes: string[];
  selectors: string[];
  why: string;
}[] = [
  {
    file: `${DEMO}/ProductDemo.module.css`,
    drawnBy: [
      `${DEMO}/ProductWindow.tsx`,
      `${DEMO}/ProductWindowParts.tsx`,
      `${DEMO}/ProductWindowWorkspace.tsx`,
    ],
    // The stage the window stands on, which LandingDemo.tsx draws around it.
    classes: ['scene', 'floor', 'rig'],
    // The hero's stage bar, which runs for its stage's length (`--dur`).
    selectors: [".flowStep[data-state='current'] .flowBar[data-running='true']"],
    why:
      "the home page's product window plays a script: its transitions are paced with " +
      'the beats of demoScript.ts and useDemoPlayer.ts, and a stage bar runs for its stage',
  },
];

/** Class lists paced with something other than the interface, each as written. */
const PACED_CLASSES: { file: string; runs: string[]; why: string }[] = [
  {
    file: 'app/(agents)/admin/settings/DinoProgress.tsx',
    runs: [
      'absolute bottom-0 left-0 h-1 rounded-full bg-accent transition-[width] duration-1000 ease-out',
      'absolute bottom-1 transition-[left] duration-1000 ease-out',
    ],
    why: 'the update bar glides for a second between the progress servers report every 3 seconds',
  },
];

/** A time, a timing keyword or a timing function, as CSS writes them. */
const RAW_TIMING =
  /(?:cubic-bezier|steps|linear)\([^)]*\)|(?<![\w.-])(?:\d+\.?\d*|\.\d+)m?s(?![\w-])|(?<![\w-])(?:ease(?:-in-out|-in|-out)?|linear|step-start|step-end)(?![\w-])/g;

/** No time at all, which is how a duration switches motion off. */
const ZERO_TIME = /^0+(?:\.0+)?m?s$/;

/** The raw durations and easings in a CSS value, leaving the tokens out. */
function rawTimings(value: string): string[] {
  const rest = value.replace(TOKEN_USE, ' ');
  return [...rest.matchAll(RAW_TIMING)].map(([match]) => match).filter((m) => !ZERO_TIME.test(m));
}

/** The items of a CSS list: `a 1s, b cubic-bezier(0, 0, 1, 1)` is two. */
function listItems(value: string): string[] {
  const items: string[] = [];
  let depth = 0;
  let start = 0;
  for (let index = 0; index < value.length; index += 1) {
    const char = value[index];
    if (char === '(') depth += 1;
    else if (char === ')') depth -= 1;
    else if (char === ',' && depth === 0) {
      items.push(value.slice(start, index));
      start = index + 1;
    }
  }
  return [...items, value.slice(start)];
}

/**
 * What in a `transition` or `animation` value is not a token: raw timings,
 * and variables that are not tokens (`var(--dur)`). Nothing, for a loop; the
 * other items of the same list are still read.
 */
export function rawMotion(value: string): string[] {
  return listItems(value.replace(TOKEN_USE, ' ')).flatMap((item) => {
    if (/\binfinite\b/.test(item)) return [];
    const variables = [...item.matchAll(/var\([^)]*\)/g)].map(([match]) => match);
    return [...variables, ...rawTimings(item.replace(/var\([^)]*\)/g, ' '))];
  });
}

const MOTION_PROPERTY = /^(?:transition|animation)(?:-duration|-timing-function)?$/;

/** The same properties as script names them on a style: `transitionDuration`. */
const MOTION_STYLE_KEY = /^(?:transition|animation)(?:Duration|TimingFunction)?$/;

/** A class without its variants: `motion-safe:duration-200` is `duration-200`. */
function utilityOf(token: string): string {
  let depth = 0;
  let start = 0;
  for (let index = 0; index < token.length; index += 1) {
    const char = token[index];
    if (char === '[') depth += 1;
    else if (char === ']') depth -= 1;
    else if (char === ':' && depth === 0) start = index + 1;
  }
  return token.slice(start).replace(/^!/, '');
}

/** A `duration-*` or `ease-*` class: a token's, one Tailwind makes, or none. */
function timingClass(kind: 'duration' | 'ease', value: string): string | null {
  if (TAILWIND_NAMES[kind].has(value)) return null;
  const made = TAILWIND_UTILITIES[kind].has(value) || /^\[.+\]$/.test(value);
  if (!made) return null;
  return kind === 'duration' ? 'a duration' : 'an easing';
}

/** Why a Tailwind class sets a duration or easing that is not a token, or null. */
export function rawMotionClass(token: string): string | null {
  const utility = utilityOf(token);
  const timing = /^(duration|ease)-(.+)$/.exec(utility);
  if (timing) return timingClass(timing[1] as 'duration' | 'ease', timing[2]);
  const arbitrary = /^animate-\[(.+)\]$/.exec(utility);
  if (arbitrary) return rawMotion(arbitrary[1].replace(/_/g, ' ')).length ? 'an animation' : null;
  const named = /^animate-(.+)$/.exec(utility);
  if (named && named[1] in ANIMATIONS && !LOOPING_ANIMATIONS.has(named[1])) {
    return rawMotion(ANIMATIONS[named[1]]).length ? 'an animation' : null;
  }
  const property = /^\[([a-z-]+):(.+)\]$/.exec(utility);
  if (property && MOTION_PROPERTY.test(property[1])) {
    return rawMotion(property[2].replace(/_/g, ' ')).length ? `a ${property[1]}` : null;
  }
  return null;
}

/** A class that script finishes: `duration-${pace}`, `'ease-' + curve`. */
const FINISHED_IN_SCRIPT = /(?:^|\s)(?:\S*:)?!?(duration|ease|animate)-\[?$/;

/** A string, or a piece of a template between its `${...}` holes, read as a class list. */
interface ClassRun {
  file: string;
  line: number;
  text: string;
}

/** A module of the app, parsed, with what its names stand for. */
interface Module {
  file: string;
  source: ts.SourceFile;
  /** What each name declared here holds: a constant's value, a function's body. */
  declarations: Map<string, ts.Node[]>;
  /** Each imported name: the module it comes from, and its name there. */
  imports: Map<string, { file: string; name: string }>;
}

/** A name that holds classes: `className`, `contentClassName`, `ROW_CLASSES`, `itemClass`. */
const CLASS_HOLDER = /class(?:es|name)?$/i;

/** Functions that join class lists. */
const CLASS_JOINERS = new Set(['cn', 'clsx', 'classnames', 'classNames', 'twMerge', 'twJoin']);

const MODULE_ENDINGS = ['', '.ts', '.tsx', '/index.ts', '/index.tsx'];

/** The app's module an import names, if it is one. */
function moduleNamed(from: string, specifier: string, modules: Map<string, unknown>) {
  let base: string;
  if (specifier.startsWith('@/')) base = specifier.slice(2);
  else if (specifier.startsWith('.')) base = join(dirname(from), specifier);
  else return undefined;
  return MODULE_ENDINGS.map((ending) => base + ending).find((path) => modules.has(path));
}

function nameOf(node: ts.Node): string | undefined {
  if (ts.isIdentifier(node) || ts.isStringLiteral(node)) return node.text;
  return undefined;
}

function recordImports(node: ts.ImportDeclaration, mod: Module, modules: Map<string, unknown>) {
  const specifier = node.moduleSpecifier;
  if (!ts.isStringLiteral(specifier)) return;
  const from = moduleNamed(mod.file, specifier.text, modules);
  const bindings = node.importClause?.namedBindings;
  if (!from || !bindings || !ts.isNamedImports(bindings)) return;
  for (const element of bindings.elements) {
    mod.imports.set(element.name.text, {
      file: from,
      name: (element.propertyName ?? element.name).text,
    });
  }
}

function declare(mod: Module, name: string, value: ts.Node | undefined) {
  if (!value) return;
  mod.declarations.set(name, [...(mod.declarations.get(name) ?? []), value]);
}

function parseModule(file: string, text: string, modules: Map<string, unknown>): Module {
  const source = ts.createSourceFile(file, text, ts.ScriptTarget.Latest, true, ts.ScriptKind.TSX);
  const mod: Module = { file, source, declarations: new Map(), imports: new Map() };
  const visit = (node: ts.Node): void => {
    if (ts.isImportDeclaration(node)) recordImports(node, mod, modules);
    else if (ts.isVariableDeclaration(node) && ts.isIdentifier(node.name)) {
      declare(mod, node.name.text, node.initializer);
    } else if (ts.isFunctionDeclaration(node) && node.name) {
      declare(mod, node.name.text, node.body);
    }
    ts.forEachChild(node, visit);
  };
  visit(source);
  return mod;
}

/** Where a module says, of its own accord, that it is writing classes. */
function classRoots(mod: Module): ts.Node[] {
  const roots: ts.Node[] = [];
  const visit = (node: ts.Node): void => {
    if (ts.isJsxAttribute(node) && CLASS_HOLDER.test(node.name.getText(mod.source))) {
      if (node.initializer) roots.push(node.initializer);
    } else if (ts.isCallExpression(node) && CLASS_JOINERS.has(nameOf(node.expression) ?? '')) {
      roots.push(...node.arguments);
    } else if (
      (ts.isVariableDeclaration(node) ||
        ts.isPropertyAssignment(node) ||
        ts.isFunctionDeclaration(node)) &&
      node.name &&
      CLASS_HOLDER.test(nameOf(node.name) ?? '')
    ) {
      const value = ts.isFunctionDeclaration(node) ? node.body : node.initializer;
      if (value) roots.push(value);
    }
    ts.forEachChild(node, visit);
  };
  visit(mod.source);
  return roots;
}

/** A name used as a value, not a property's or an attribute's own name. */
function isReference(node: ts.Identifier): boolean {
  const parent = node.parent;
  if (ts.isPropertyAccessExpression(parent) && parent.name === node) return false;
  if ((ts.isPropertyAssignment(parent) || ts.isJsxAttribute(parent)) && parent.name === node) {
    return false;
  }
  return true;
}

/**
 * The class runs of every module: the strings at its class roots, and in
 * the constants and functions those name, followed across imports.
 */
export function classRunsOf(modules: Map<string, Module>): ClassRun[] {
  const runs: ClassRun[] = [];
  const seen = new Set<ts.Node>();
  const queue: { mod: Module; node: ts.Node }[] = [];
  const follow = (mod: Module, name: string) => {
    const imported = mod.imports.get(name);
    const home = imported ? modules.get(imported.file) : mod;
    const declared = home?.declarations.get(imported?.name ?? name) ?? [];
    for (const node of declared) queue.push({ mod: home!, node });
  };
  const run = (mod: Module, node: ts.Node, text: string) => {
    const line = mod.source.getLineAndCharacterOfPosition(node.getStart(mod.source)).line;
    runs.push({ file: mod.file, line: line + 1, text });
  };
  const visit = (mod: Module, node: ts.Node): void => {
    if (seen.has(node)) return;
    seen.add(node);
    if (ts.isStringLiteral(node) || ts.isNoSubstitutionTemplateLiteral(node)) {
      run(mod, node, node.text);
    } else if (ts.isTemplateExpression(node)) {
      run(mod, node, `${node.head.text}\${}`);
      node.templateSpans.forEach((span, index) => {
        const hole = index < node.templateSpans.length - 1 ? '${}' : '';
        run(mod, span.literal, `${span.literal.text}${hole}`);
      });
    } else if (ts.isIdentifier(node) && isReference(node)) {
      follow(mod, node.text);
    }
    ts.forEachChild(node, (child) => visit(mod, child));
  };
  for (const mod of modules.values()) {
    for (const node of classRoots(mod)) queue.push({ mod, node });
  }
  while (queue.length) {
    const next = queue.shift()!;
    visit(next.mod, next.node);
  }
  return runs;
}

function pacedRun(run: ClassRun): boolean {
  return PACED_CLASSES.some(
    (paced) => paced.file === run.file && paced.runs.includes(run.text.trim()),
  );
}

/** Raw motion in one class run, as `file:line: what`. */
function runMotion(run: ClassRun): string[] {
  const at = `${run.file}:${run.line}`;
  const text = run.text.replaceAll('${}', ' ${} ');
  const found: string[] = [];
  if (/cubic-bezier\(|steps\(/.test(text)) found.push(`${at}: an easing in "${run.text.trim()}"`);
  // Before a hole, or at the end of a string that is added to.
  for (const piece of run.text.split('${}')) {
    const finished = FINISHED_IN_SCRIPT.exec(piece);
    if (finished) found.push(`${at}: a ${finished[1]}-* class finished in script, "${run.text}"`);
  }
  if (pacedRun(run)) return found;
  for (const token of text.split(/\s+/).filter((part) => part && part !== '${}')) {
    const raw = rawMotionClass(token);
    if (raw) found.push(`${at}: "${token}" sets ${raw}`);
  }
  return found;
}

/**
 * Whether an expression's duration comes from the tokens: it names one, itself
 * or through a constant or function of the same file, and no other number.
 */
function tokenDuration(node: ts.Node, file: ts.SourceFile): boolean {
  let token = false;
  let raw = false;
  const visit = (child: ts.Node, resolve: boolean): void => {
    if (ts.isNumericLiteral(child) && Number(child.text) !== 0) raw = true;
    const member = ts.isPropertyAccessExpression(child.parent) && child.parent.name === child;
    if (ts.isIdentifier(child) && !member) {
      if (child.text.startsWith('UI_DURATION_')) token = true;
      else if (resolve) {
        const declared = declarationNamed(file, child.text);
        if (declared) visit(declared, false);
      }
    }
    ts.forEachChild(child, (next) => visit(next, resolve));
  };
  visit(node, true);
  return token && !raw;
}

/** The value of the constant, or the body of the function, called `name`. */
function declarationNamed(file: ts.SourceFile, name: string): ts.Node | undefined {
  let found: ts.Node | undefined;
  const visit = (node: ts.Node): void => {
    if (ts.isVariableDeclaration(node) && ts.isIdentifier(node.name) && node.name.text === name) {
      found = node.initializer;
    } else if (ts.isFunctionDeclaration(node) && node.name?.text === name) {
      found = node.body;
    }
    if (!found) ts.forEachChild(node, visit);
  };
  visit(file);
  return found;
}

/** A Web Animation's options, written in place or as a constant of the same file. */
function animationOptions(node: ts.Expression | undefined, file: ts.SourceFile) {
  if (node && ts.isIdentifier(node)) {
    const declared = declarationNamed(file, node.text);
    return declared && ts.isObjectLiteralExpression(declared) ? declared : undefined;
  }
  return node && ts.isObjectLiteralExpression(node) ? node : undefined;
}

/** What a Web Animation at `node` takes from somewhere other than lib/motion.ts. */
function animationMotion(node: ts.CallExpression, file: ts.SourceFile, at: string): string[] {
  const options = animationOptions(node.arguments[1], file);
  const property = (key: string) =>
    options?.properties.find((p) => p.name && ts.isIdentifier(p.name) && p.name.text === key);
  const duration = property('duration');
  const easing = property('easing');
  const durationValue =
    duration && ts.isPropertyAssignment(duration) ? duration.initializer : duration?.name;
  const found: string[] = [];
  if (!durationValue || !tokenDuration(durationValue, file)) {
    found.push(`${at}: a duration not from lib/motion.ts`);
  }
  if (
    !easing ||
    !ts.isPropertyAssignment(easing) ||
    !EASING_NAMES.has(easing.initializer.getText(file))
  ) {
    found.push(`${at}: an easing other than UI_EASE`);
  }
  return found;
}

/** Each `.animate()` whose duration or easing is not from lib/motion.ts. */
export function rawWebAnimations(source: string, name = 'example.ts'): string[] {
  const file = ts.createSourceFile(name, source, ts.ScriptTarget.Latest, true, ts.ScriptKind.TSX);
  const found: string[] = [];
  const visit = (node: ts.Node): void => {
    if (
      ts.isCallExpression(node) &&
      ts.isPropertyAccessExpression(node.expression) &&
      node.expression.name.text === 'animate' &&
      node.arguments.length > 0
    ) {
      const line = file.getLineAndCharacterOfPosition(node.getStart()).line + 1;
      found.push(...animationMotion(node, file, `${name}:${line}`));
    }
    ts.forEachChild(node, visit);
  };
  visit(file);
  return found;
}

/**
 * A style value written in script, as CSS would read it: a token's name in a
 * template stands for the token, and anything else computed is a variable.
 */
function styleText(node: ts.TemplateExpression, file: ts.SourceFile): string {
  let text = node.head.text;
  for (const span of node.templateSpans) {
    let after = span.literal.text;
    if (EASING_NAMES.has(span.expression.getText(file))) text += 'var(--ui-ease)';
    else if (tokenDuration(span.expression, file) && after.startsWith('ms')) {
      text += 'var(--ui-duration-fast)';
      after = after.slice(2);
    } else text += 'var(--computed)';
    text += after;
  }
  return text;
}

/** What in a motion style set from script is not a token. */
function styleMotion(node: ts.Expression, file: ts.SourceFile): string[] {
  if (ts.isParenthesizedExpression(node) || ts.isAsExpression(node)) {
    return styleMotion(node.expression, file);
  }
  if (ts.isConditionalExpression(node)) {
    return [...styleMotion(node.whenTrue, file), ...styleMotion(node.whenFalse, file)];
  }
  if (ts.isStringLiteral(node) || ts.isNoSubstitutionTemplateLiteral(node)) {
    return rawMotion(node.text);
  }
  if (ts.isTemplateExpression(node)) return rawMotion(styleText(node, file));
  if (ts.isNumericLiteral(node)) return Number(node.text) === 0 ? [] : [node.text];
  const declared = ts.isIdentifier(node) ? declarationNamed(file, node.text) : undefined;
  if (declared && ts.isExpression(declared)) return styleMotion(declared, file);
  return [node.getText(file)];
}

/** The motion style a node sets, if it sets one: its value. */
function styleSet(node: ts.Node): ts.Expression | undefined {
  // `style={{ transition: ... }}`, or any object that names the property.
  if (ts.isPropertyAssignment(node)) {
    const key = nameOf(node.name) ?? '';
    return MOTION_STYLE_KEY.test(key) || MOTION_PROPERTY.test(key) ? node.initializer : undefined;
  }
  // `element.style.transition = ...`
  if (
    ts.isBinaryExpression(node) &&
    node.operatorToken.kind === ts.SyntaxKind.EqualsToken &&
    ts.isPropertyAccessExpression(node.left) &&
    MOTION_STYLE_KEY.test(node.left.name.text) &&
    /(?:^|\.)style$/.test(node.left.expression.getText())
  ) {
    return node.right;
  }
  // `element.style.setProperty('transition', ...)`
  if (
    ts.isCallExpression(node) &&
    ts.isPropertyAccessExpression(node.expression) &&
    node.expression.name.text === 'setProperty' &&
    MOTION_PROPERTY.test(nameOf(node.arguments[0] ?? node) ?? '')
  ) {
    return node.arguments[1];
  }
  return undefined;
}

/** Raw motion a module sets from script: styles and Web Animations. */
function scriptMotion(mod: Module): string[] {
  const file = mod.source;
  const found: string[] = [];
  const visit = (node: ts.Node): void => {
    const value = styleSet(node);
    if (value) {
      const raw = styleMotion(value, file);
      const line = file.getLineAndCharacterOfPosition(node.getStart(file)).line + 1;
      if (raw.length) found.push(`${mod.file}:${line}: a style sets ${raw.join(', ')}`);
    }
    ts.forEachChild(node, visit);
  };
  visit(file);
  if (file.text.includes('.animate(')) found.push(...rawWebAnimations(file.text, mod.file));
  return found;
}

/** Raw motion in the given modules, by their paths under src: classes, styles, animations. */
export function componentMotion(sources: Map<string, string>): string[] {
  const modules = new Map<string, Module>();
  for (const [file, text] of sources) modules.set(file, parseModule(file, text, sources));
  return [
    ...classRunsOf(modules).flatMap(runMotion),
    ...[...modules.values()].flatMap(scriptMotion),
  ];
}

function filesUnder(dir: string, pattern: RegExp): string[] {
  return readdirSync(dir).flatMap((entry) => {
    const full = join(dir, entry);
    if (statSync(full).isDirectory()) return filesUnder(full, pattern);
    return pattern.test(entry) ? [full] : [];
  });
}

/** The CSS module classes a component draws: `styles.window`. */
function classesDrawnBy(file: string): string[] {
  const source = readFileSync(join(SRC, file), 'utf8');
  return [...source.matchAll(/\bstyles\.(\w+)/g)].map(([, name]) => name);
}

/** A rule's selectors, each joined with the rules it is nested in. */
function selectorsOf(node: postcss.Container | postcss.Document | undefined): string[] {
  if (!node || node.type === 'root' || node.type === 'document') return [''];
  const outer = selectorsOf(node.parent);
  if (node.type !== 'rule') return outer;
  return outer.flatMap((parent) =>
    (node as postcss.Rule).selectors.map((selector) => {
      if (!parent) return selector;
      return selector.includes('&') ? selector.replaceAll('&', parent) : `${parent} ${selector}`;
    }),
  );
}

const PACED_RULE_CLASSES = PACED_RULES.map(
  (paced) => new Set([...paced.drawnBy.flatMap(classesDrawnBy), ...paced.classes]),
);

/** Whether every selector of a rule is one a paced exemption covers. */
function pacedRule(file: string, selectors: string[]): boolean {
  return PACED_RULES.some((paced, index) => {
    if (paced.file !== file) return false;
    const owned = (selector: string) => {
      const classes = [...selector.matchAll(/\.(-?[_a-zA-Z][\w-]*)/g)].map(([, name]) => name);
      return classes.length > 0 && classes.every((name) => PACED_RULE_CLASSES[index].has(name));
    };
    return selectors.every((selector) => paced.selectors.includes(selector) || owned(selector));
  });
}

/** Raw motion in a stylesheet, as `file:line: what`. */
function stylesheetMotion(path: string): string[] {
  const file = relative(SRC, path);
  const root = postcss.parse(readFileSync(path, 'utf8'), { from: path });
  const found: string[] = [];
  root.walkDecls((decl) => {
    if (pacedRule(file, selectorsOf(decl.parent))) return;
    const at = `${file}:${decl.source?.start?.line}`;
    if (decl.prop.startsWith('--')) {
      if (path === GLOBALS && decl.prop in TOKENS) return;
      const raw = rawTimings(decl.value);
      if (raw.length) found.push(`${at}: ${decl.prop} holds ${raw.join(', ')}`);
      return;
    }
    if (!MOTION_PROPERTY.test(decl.prop)) return;
    const raw = rawMotion(decl.value);
    if (raw.length) found.push(`${at}: ${decl.prop}: ${decl.value} (${raw.join(', ')})`);
  });
  root.walkAtRules('apply', (rule) => {
    for (const token of rule.params.split(/\s+/)) {
      const raw = rawMotionClass(token);
      if (raw) found.push(`${file}:${rule.source?.start?.line}: @apply ${token} sets ${raw}`);
    }
  });
  return found;
}

/** Every component and module of the app, by its path under src. */
function appSources(): Map<string, string> {
  const paths = filesUnder(SRC, /\.tsx?$/).filter(
    (path) => !/\.test\.tsx?$/.test(path) && path !== MOTION_MODULE,
  );
  return new Map(paths.map((path) => [relative(SRC, path), readFileSync(path, 'utf8')]));
}

const HOW =
  'Use the motion tokens: a hover or press needs no duration of its own (the fast token), ' +
  'something arriving takes duration-enter or var(--ui-duration-enter), something leaving ' +
  'duration-exit or var(--ui-duration-exit), on var(--ui-ease); a transform takes a spring ' +
  '(duration-snappy ease-spring-snappy, or smooth, or gentle); script uses lib/motion.ts';

function tokenDefinitions(): Record<string, string> {
  const defined: Record<string, string> = {};
  postcss.parse(readFileSync(GLOBALS, 'utf8')).walkDecls((decl) => {
    // A long `linear()` is wrapped over several lines by the formatter.
    if (decl.prop in TOKENS)
      defined[decl.prop] = decl.value
        .replace(/\s+/g, ' ')
        .replace(/\( /g, '(')
        .replace(/ \)/g, ')');
  });
  return defined;
}

describe('motion tokens', () => {
  it('defines each token in globals.css as lib/motion.ts repeats it', () => {
    expect(tokenDefinitions()).toEqual(TOKENS);
    // An exit is about 30% faster than an entrance.
    expect(UI_DURATION_EXIT_MS / UI_DURATION_ENTER_MS).toBeGreaterThanOrEqual(0.65);
    expect(UI_DURATION_EXIT_MS / UI_DURATION_ENTER_MS).toBeLessThanOrEqual(0.75);
  });

  it('gives a Tailwind transition with no timing of its own the fast token and the easing', () => {
    expect(THEME.transitionDuration).toMatchObject({ DEFAULT: 'var(--ui-duration-fast)' });
    expect(THEME.transitionTimingFunction).toMatchObject({ DEFAULT: 'var(--ui-ease)' });
    expect([...TAILWIND_NAMES.duration].sort()).toEqual([
      'enter',
      'exit',
      'fast',
      'gentle',
      'smooth',
      'snappy',
    ]);
    // Each spring has the duration of the same name, and only `snappy` overshoots.
    expect([...TAILWIND_NAMES.ease].sort()).toEqual([
      'spring-gentle',
      'spring-smooth',
      'spring-snappy',
    ]);
    const stops = (curve: string) => curve.slice('linear('.length, -1).split(',').map(Number);
    expect(Math.max(...stops(UI_SPRING_SNAPPY))).toBeGreaterThan(1);
    expect(Math.max(...stops(UI_SPRING_SNAPPY))).toBeLessThan(1.06);
    expect(Math.max(...stops(UI_SPRING_SMOOTH))).toBe(1);
    expect(UI_SPRING_GENTLE).toBe(UI_SPRING_SMOOTH);
  });

  it('finds no duration or easing but the tokens in a stylesheet', () => {
    const found = filesUnder(SRC, /\.css$/).flatMap(stylesheetMotion);
    expect(found, HOW).toEqual([]);
  });

  it('finds no duration or easing but the tokens in a component', () => {
    expect(componentMotion(appSources()), HOW).toEqual([]);
  }, 30_000);

  it('keeps each paced exemption in use', () => {
    PACED_RULES.forEach((paced, index) => {
      const covered: string[][] = [];
      postcss.parse(readFileSync(join(SRC, paced.file), 'utf8')).walkDecls((decl) => {
        if (MOTION_PROPERTY.test(decl.prop) && rawMotion(decl.value).length) {
          covered.push(selectorsOf(decl.parent));
        }
      });
      expect(PACED_RULE_CLASSES[index].size, paced.why).toBeGreaterThan(paced.classes.length);
      expect(
        covered.some((selectors) => pacedRule(paced.file, selectors)),
        paced.why,
      ).toBe(true);
      for (const selector of paced.selectors) expect(covered.flat(), paced.why).toContain(selector);
    });
    for (const paced of PACED_CLASSES) {
      const runs = componentMotion(
        new Map([[paced.file, readFileSync(join(SRC, paced.file), 'utf8')]]),
      );
      expect(runs, paced.why).toEqual([]);
      const written = classRunsOf(
        new Map([
          [
            paced.file,
            parseModule(paced.file, readFileSync(join(SRC, paced.file), 'utf8'), new Map()),
          ],
        ]),
      ).map((run) => run.text.trim());
      for (const run of paced.runs) {
        expect(written, paced.why).toContain(run);
        expect(
          run.split(/\s+/).some((token) => rawMotionClass(token)),
          paced.why,
        ).toBe(true);
      }
    }
  });
});

describe('the motion guard', () => {
  it('reads raw durations, easings and variables in a CSS value', () => {
    expect(rawMotion('opacity 0.3s ease')).toEqual(['0.3s', 'ease']);
    expect(rawMotion('transform .12s cubic-bezier(0.2, 0, 0, 1), color 150ms')).toEqual([
      '.12s',
      'cubic-bezier(0.2, 0, 0, 1)',
      '150ms',
    ]);
    expect(rawMotion('grow var(--dur) linear both')).toEqual(['var(--dur)', 'linear']);
    expect(rawMotion('opacity var(--ui-duration-enter) var(--ui-ease)')).toEqual([]);
    expect(rawMotion('none')).toEqual([]);
    expect(rawMotion('opacity 0s')).toEqual([]);
    // A loop keeps its own rhythm, and only the loop does.
    expect(rawMotion('spin 0.8s linear infinite')).toEqual([]);
    expect(rawMotion('spin 0.8s linear infinite, fade 0.3s cubic-bezier(0, 0, 1, 1)')).toEqual([
      '0.3s',
      'cubic-bezier(0, 0, 1, 1)',
    ]);
    // A keyframe or property name is not an easing.
    expect(rawMotion('ui-fade-in var(--ui-duration-enter) var(--ui-ease)')).toEqual([]);
  });

  it('reads Tailwind classes as Tailwind does', () => {
    expect(rawMotionClass('duration-200')).toBe('a duration');
    expect(rawMotionClass('motion-safe:duration-[300ms]')).toBe('a duration');
    expect(rawMotionClass('ease-out')).toBe('an easing');
    expect(rawMotionClass('ease-[var(--ui-ease)]')).toBe('an easing');
    expect(rawMotionClass('animate-[landing-fade_.25s_ease]')).toBe('an animation');
    expect(rawMotionClass('animate-[spin_1s_linear_infinite,fade_.2s_ease]')).toBe('an animation');
    expect(rawMotionClass('[transition:opacity_1s]')).toBe('a transition');
    expect(rawMotionClass('[@media(pointer:coarse)]:duration-150')).toBe('a duration');

    expect(rawMotionClass('transition-colors')).toBeNull();
    expect(rawMotionClass('duration-enter')).toBeNull();
    expect(rawMotionClass('motion-safe:duration-exit')).toBeNull();
    expect(rawMotionClass('motion-safe:animate-pulse')).toBeNull();
    expect(rawMotionClass('animate-spin')).toBeNull();
    expect(
      rawMotionClass('animate-[landing-fade_var(--ui-duration-enter)_var(--ui-ease)]'),
    ).toBeNull();
    expect(rawMotionClass('[@media(pointer:coarse)]:min-h-11')).toBeNull();
    // Words Tailwind makes no class of.
    expect(rawMotionClass('ease-of-use')).toBeNull();
    expect(rawMotionClass('duration-long')).toBeNull();
    expect(rawMotionClass('animate-bounce-in')).toBeNull();
  });

  it('reads classes where they are classes, across imports', () => {
    const found = componentMotion(
      new Map([
        [
          'components/Row.tsx',
          [
            "import { ROW, rowTone } from '@/lib/rows';",
            'export function Row({ on, pace }: { on: boolean; pace: string }) {',
            '  return (',
            '    <p title="ease-in" className={`${ROW} ${rowTone(on)} duration-${pace}`}>',
            "      {t('rows.easeIn', 'ease-in-out')} {on && 'duration-300'}",
            '    </p>',
            '  );',
            '}',
            "const badgeClass = 'ease-out';",
            "const panel = clsx('motion-safe:duration-[90ms]');",
            "const tile = <i className={'transition-opacity ease-' + curve} />;",
          ].join('\n'),
        ],
        [
          'lib/rows.ts',
          [
            "export const ROW = 'transition-colors duration-200';",
            "export const rowTone = (on: boolean) => (on ? 'ease-in' : 'ease-linear');",
            "export const HELP = 'Choose ease-in or a duration-200 pause';",
          ].join('\n'),
        ],
      ]),
    );
    expect(found).toEqual([
      'components/Row.tsx:4: a duration-* class finished in script, " duration-${}"',
      'components/Row.tsx:9: "ease-out" sets an easing',
      'components/Row.tsx:10: "motion-safe:duration-[90ms]" sets a duration',
      'components/Row.tsx:11: a ease-* class finished in script, "transition-opacity ease-"',
      'lib/rows.ts:1: "duration-200" sets a duration',
      'lib/rows.ts:2: "ease-in" sets an easing',
      'lib/rows.ts:2: "ease-linear" sets an easing',
    ]);
  });

  it('exempts a paced class list as written, and nothing else in its file', () => {
    const [paced] = PACED_CLASSES;
    const found = componentMotion(
      new Map([
        [
          paced.file,
          [
            `export const Bar = () => <i className="${paced.runs[0]}" />;`,
            'export const Other = () => <i className="transition-[left] duration-1000 ease-out" />;',
          ].join('\n'),
        ],
      ]),
    );
    expect(found).toEqual([
      `${paced.file}:2: "duration-1000" sets a duration`,
      `${paced.file}:2: "ease-out" sets an easing`,
    ]);
  });

  it('reads motion styles set from script', () => {
    const found = componentMotion(
      new Map([
        [
          'x.tsx',
          [
            "element.style.transition = 'opacity 0.3s ease';",
            'element.style.transitionDuration = `${ms}ms`;',
            "element.style.setProperty('transition-timing-function', 'ease-in');",
            'const a = <div style={{ transitionDuration: 300 }} />;',
            "const b = <div style={{ animation: 'spin 1s linear infinite, fade 0.2s ease' }} />;",
            'element.style.transition = `opacity ${UI_DURATION_FAST_MS}ms ${UI_EASE}`;',
            "const c = <div style={{ transition: 'opacity var(--ui-duration-fast) var(--ui-ease)' }} />;",
            "const d = <div style={{ animation: 'spin 0.8s linear infinite', transitionDuration: 0 }} />;",
          ].join('\n'),
        ],
      ]),
    );
    expect(found).toEqual([
      'x.tsx:1: a style sets 0.3s, ease',
      'x.tsx:2: a style sets var(--computed)',
      'x.tsx:3: a style sets ease-in',
      'x.tsx:4: a style sets 300',
      'x.tsx:5: a style sets 0.2s, ease',
    ]);
  });

  it('asks a Web Animation for its duration and easing from lib/motion.ts', () => {
    expect(
      rawWebAnimations(
        [
          "import { UI_DURATION_ENTER_MS, UI_DURATION_EXIT_MS, UI_EASE } from '@/lib/motion';",
          'const PACE = { open: UI_DURATION_ENTER_MS, close: UI_DURATION_EXIT_MS };',
          'el.animate(frames, { duration: UI_DURATION_ENTER_MS, easing: UI_EASE });',
          'el.animate(frames, { duration: PACE[direction], easing: UI_EASE, fill: "forwards" });',
          'function paceOf(from, to) { return to > from ? UI_DURATION_ENTER_MS : UI_DURATION_EXIT_MS; }',
          'el.animate(frames, { duration: paceOf(from, 0), easing: UI_EASE });',
          'const TIMING = { duration: UI_DURATION_ENTER_MS, easing: UI_EASE, fill: "none" };',
          'el.animate(frames, TIMING);',
        ].join('\n'),
      ),
    ).toEqual([]);
    expect(
      rawWebAnimations(
        [
          'const DURATION_MS = 180;',
          'el.animate(frames, { duration: DURATION_MS, easing: UI_EASE });',
          "el.animate(frames, { duration: UI_DURATION_FAST_MS, easing: 'ease-out' });",
          'el.animate(frames, 300);',
          'el.animate(frames, { duration: UI_DURATION_FAST_MS + 40, easing: UI_EASE });',
          'const SLOW = UI_DURATION_ENTER_MS * 2;',
          'el.animate(frames, { duration: SLOW, easing: UI_EASE });',
          'const TIMING = { duration: 200, easing: UI_EASE };',
          'el.animate(frames, TIMING);',
        ].join('\n'),
      ),
    ).toEqual([
      'example.ts:2: a duration not from lib/motion.ts',
      'example.ts:3: an easing other than UI_EASE',
      'example.ts:4: a duration not from lib/motion.ts',
      'example.ts:4: an easing other than UI_EASE',
      'example.ts:5: a duration not from lib/motion.ts',
      'example.ts:7: a duration not from lib/motion.ts',
      'example.ts:9: a duration not from lib/motion.ts',
    ]);
  });
});
