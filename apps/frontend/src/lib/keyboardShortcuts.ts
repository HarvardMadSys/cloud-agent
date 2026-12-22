/** Fields own keyboard input, including themed select triggers and option lists. */
export const KEYBOARD_INPUT_SELECTOR =
  'input, textarea, select, [role="combobox"], [role="listbox"], [contenteditable="true"]';

/**
 * An Escape press no handler has used yet: not a key held down and repeating,
 * and not one an earlier handler already took with `preventDefault`. Takes a
 * DOM event or React's.
 */
export function isFreshEscape(event: {
  key: string;
  repeat: boolean;
  defaultPrevented: boolean;
}): boolean {
  return event.key === 'Escape' && !event.repeat && !event.defaultPrevented;
}

export const SHORTCUT_ACTIONS = ['search', 'sidebar', 'workspace'] as const;
export type ShortcutAction = (typeof SHORTCUT_ACTIONS)[number];

/**
 * Whether the primary modifier is Command: on a Mac, iPhone or iPad. There,
 * Control with a letter edits text (Ctrl+K deletes to the end of the line,
 * Ctrl+B moves back a character), so app chords answer to Command alone.
 * Everywhere else they answer to Control alone.
 *
 * Read when a key is pressed. A server render has no platform to read and
 * says no; rendered hints come from `useApplePlatform`, which corrects that
 * after hydration.
 */
export function isApplePlatform(): boolean {
  if (typeof navigator === 'undefined') return false;
  const hint = (navigator as Navigator & { userAgentData?: { platform?: unknown } }).userAgentData;
  const platform =
    typeof hint?.platform === 'string' && hint.platform ? hint.platform : navigator.platform;
  return /^(mac|ios|iphone|ipad|ipod)/i.test(platform ?? '');
}

/** Exactly the primary modifier is held: Command on Apple platforms, Control elsewhere. */
export function hasPrimaryModifier(event: { metaKey: boolean; ctrlKey: boolean }): boolean {
  return isApplePlatform() ? event.metaKey && !event.ctrlKey : event.ctrlKey && !event.metaKey;
}

/** A chord on the primary modifier as hints write it: "⌘ + Enter", "Ctrl + Shift + K". */
export function chordLabel(key: string, apple: boolean, shift = false): string {
  return `${apple ? '⌘' : 'Ctrl'} + ${shift ? 'Shift + ' : ''}${key}`;
}

/** The same chord for `aria-keyshortcuts`, which names the modifier key. */
export function chordAriaLabel(key: string, apple: boolean, shift = false): string {
  return `${apple ? 'Meta' : 'Control'}+${shift ? 'Shift+' : ''}${key}`;
}

/** A key with the primary modifier: Command on Apple platforms, Control elsewhere. */
export interface ShortcutBinding {
  key: string;
  shift: boolean;
}
export type KeyboardShortcuts = Readonly<Record<ShortcutAction, ShortcutBinding | null>>;

export const DEFAULT_KEYBOARD_SHORTCUTS: KeyboardShortcuts = Object.freeze({
  search: Object.freeze({ key: 'k', shift: false }),
  sidebar: Object.freeze({ key: 'b', shift: false }),
  workspace: Object.freeze({ key: 'j', shift: false }),
});

export const SHORTCUT_LABELS = {
  search: 'settings.shortcuts.search',
  sidebar: 'settings.shortcuts.sidebar',
  workspace: 'settings.shortcuts.workspace',
} as const;

// Keep common editing, navigation and browser-window commands available.
// Chords outside this set may still be claimed by an OS or browser extension.
const RESERVED_KEYS = new Set('acdfhlnopqrstuvwxyz');
const RESERVED_SHIFT_KEYS = new Set('cijnpqrtwz');

export function isReservedShortcut(binding: ShortcutBinding): boolean {
  return (binding.shift ? RESERVED_SHIFT_KEYS : RESERVED_KEYS).has(binding.key);
}

function isShortcutBinding(value: unknown): value is ShortcutBinding {
  if (!value || typeof value !== 'object') return false;
  const binding = value as Partial<ShortcutBinding>;
  return (
    typeof binding.key === 'string' &&
    /^[a-z]$/.test(binding.key) &&
    typeof binding.shift === 'boolean' &&
    !isReservedShortcut(binding as ShortcutBinding)
  );
}

export function shortcutConflict(
  shortcuts: KeyboardShortcuts,
  action: ShortcutAction,
  binding: ShortcutBinding | null,
): ShortcutAction | undefined {
  if (!binding) return undefined;
  return SHORTCUT_ACTIONS.find(
    (other) =>
      other !== action &&
      shortcuts[other]?.key === binding.key &&
      shortcuts[other]?.shift === binding.shift,
  );
}

export function parseKeyboardShortcuts(value: string | null): KeyboardShortcuts {
  try {
    const record: unknown = JSON.parse(value ?? 'null');
    if (!record || typeof record !== 'object' || Array.isArray(record))
      return DEFAULT_KEYBOARD_SHORTCUTS;
    const stored = record as Record<string, unknown>;
    const next = { ...DEFAULT_KEYBOARD_SHORTCUTS };
    for (const action of SHORTCUT_ACTIONS) {
      if (stored[action] === null) next[action] = null;
      else if (isShortcutBinding(stored[action])) next[action] = stored[action];
    }
    // A malformed record must never bind one chord to two actions.
    if (SHORTCUT_ACTIONS.some((action) => shortcutConflict(next, action, next[action])))
      return DEFAULT_KEYBOARD_SHORTCUTS;
    return next;
  } catch {
    return DEFAULT_KEYBOARD_SHORTCUTS;
  }
}

export function shortcutLabel(binding: ShortcutBinding, apple: boolean): string {
  return chordLabel(binding.key.toUpperCase(), apple, binding.shift);
}

/**
 * A shortcut as a tooltip's keycap writes it, in each platform's own short
 * form: "⌘K" and "⇧⌘K" on Apple platforms, "Ctrl+K" and "Ctrl+Shift+K"
 * elsewhere.
 */
export function shortcutKeys(binding: ShortcutBinding, apple: boolean): string {
  const key = binding.key.toUpperCase();
  if (apple) return `${binding.shift ? '⇧' : ''}⌘${key}`;
  return `Ctrl+${binding.shift ? 'Shift+' : ''}${key}`;
}

export function shortcutAriaLabel(
  binding: ShortcutBinding | null,
  apple: boolean,
): string | undefined {
  return binding ? chordAriaLabel(binding.key.toUpperCase(), apple, binding.shift) : undefined;
}

/** The key that comes before the one that names a filter. */
const FILTER_PREFIX = 'f';

/**
 * Single keys the Trajectory tab answers to while focus is outside every field,
 * dialog, menu and the workspace. They take no modifier, so none of them is a
 * chord above, and Escape stays with the layers that close on it. Two keys with
 * a space between are pressed one after the other. The digits switch the views
 * from any of the three (`useViewKeys`).
 */
export const TRAJECTORY_KEYS = [
  { action: 'nextStep', key: 'j' },
  { action: 'previousStep', key: 'k' },
  { action: 'nextRun', key: ']' },
  { action: 'previousRun', key: '[' },
  { action: 'nextError', key: 'e' },
  { action: 'search', key: '/' },
  { action: 'filterErrors', key: `${FILTER_PREFIX} e` },
  { action: 'filterTools', key: `${FILTER_PREFIX} t` },
  { action: 'filterAssistant', key: `${FILTER_PREFIX} m` },
  { action: 'toggleSection', key: 'o' },
  { action: 'toggleSections', key: 'O' },
  { action: 'copyStep', key: 'c' },
  { action: 'showChat', key: '1' },
  { action: 'showTrajectory', key: '2' },
  { action: 'showContext', key: '3' },
  { action: 'help', key: '?' },
] as const;
export type TrajectoryKeyAction = (typeof TRAJECTORY_KEYS)[number]['action'];

/**
 * One of those keys as a keycap writes it, a letter as a keyboard does: `j` is
 * "J" and `f e` "F E". `O` is another key than `o`, so it is "Shift + O".
 */
export function singleKeyLabel(key: string): string {
  return /^[A-Z]$/.test(key)
    ? `Shift + ${key}`
    : key.replace(/\b[a-z]\b/g, (letter) => letter.toUpperCase());
}

/** The names `TRAJECTORY_KEYS` are listed by, in Settings and in the Trajectory's own list. */
export const TRAJECTORY_KEY_LABELS = {
  nextStep: 'trajectory.keys.nextStep',
  previousStep: 'trajectory.keys.previousStep',
  nextRun: 'trajectory.keys.nextRun',
  previousRun: 'trajectory.keys.previousRun',
  nextError: 'trajectory.keys.nextError',
  search: 'trajectory.keys.search',
  filterErrors: 'trajectory.keys.filterErrors',
  filterTools: 'trajectory.keys.filterTools',
  filterAssistant: 'trajectory.keys.filterAssistant',
  toggleSection: 'trajectory.keys.toggleSection',
  toggleSections: 'trajectory.keys.toggleSections',
  copyStep: 'trajectory.keys.copyStep',
  showChat: 'trajectory.keys.showChat',
  showTrajectory: 'trajectory.keys.showTrajectory',
  showContext: 'trajectory.keys.showContext',
  help: 'trajectory.keys.help',
} as const satisfies Record<TrajectoryKeyAction, string>;

/** Keys some layouts type with Shift, and the capital that is one on every layout. */
const SHIFTED_KEYS = new Set(['?', '/', 'O', '1', '2', '3']);

/** A press of a bare key that nothing has used: no chord, no letter with Shift, no IME input. */
function isBareKey(event: KeyboardEvent): boolean {
  if (event.defaultPrevented || event.isComposing || event.keyCode === 229) return false;
  if (event.metaKey || event.ctrlKey || event.altKey) return false;
  return !event.shiftKey || SHIFTED_KEYS.has(event.key);
}

/** Whether a key press may be the first of two that name a filter. */
export function isTrajectoryPrefix(event: KeyboardEvent): boolean {
  return isBareKey(event) && event.key === FILTER_PREFIX;
}

/**
 * The Trajectory action a key press asks for. After the filter prefix a key
 * that names no filter means what it does alone. Shift is allowed only for
 * `SHIFTED_KEYS`; Command, Control and Alt never.
 */
export function trajectoryKeyAction(
  event: KeyboardEvent,
  prefixed = false,
): TrajectoryKeyAction | null {
  if (!isBareKey(event)) return null;
  const actionOf = (key: string) => TRAJECTORY_KEYS.find((item) => item.key === key)?.action;
  const filter = prefixed ? actionOf(`${FILTER_PREFIX} ${event.key}`) : undefined;
  return filter ?? actionOf(event.key) ?? null;
}

/** All app handlers opt out while Settings is recording a replacement chord. */
export function matchesShortcut(event: KeyboardEvent, binding: ShortcutBinding | null): boolean {
  return Boolean(
    binding &&
    !event.defaultPrevented &&
    !event.isComposing &&
    event.keyCode !== 229 &&
    !(event.target instanceof Element && event.target.closest('[data-shortcut-recorder]')) &&
    hasPrimaryModifier(event) &&
    !event.altKey &&
    event.shiftKey === binding.shift &&
    event.key.toLowerCase() === binding.key,
  );
}
