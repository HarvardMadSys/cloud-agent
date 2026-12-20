import type { KeyboardEvent } from 'react';
import { describe, expect, it } from 'vitest';

import {
  flatten,
  menuView,
  moveTarget,
  OPENING_KEYS,
  printable,
  sections,
  startValue,
  typeaheadMatch,
  type Entry,
  type SelectItem,
} from './selectModel';

const ITEMS: SelectItem[] = [
  { value: '', label: 'Any fruit' },
  {
    label: 'Citrus',
    options: [
      { value: 'lemon', label: 'Lemon' },
      { value: 'lime', label: 'Lime', disabled: true },
    ],
  },
  { value: 'apple', label: 'Apple' },
  { label: 'Berries', options: [{ value: 'blueberry', label: 'Blueberry' }] },
];

function entries(...labels: string[]): Entry<string>[] {
  return labels.map((label, index) => ({ value: label.toLowerCase(), label, index }));
}

function key(name: string, modifiers: Partial<KeyboardEvent> = {}): KeyboardEvent {
  return {
    key: name,
    metaKey: false,
    ctrlKey: false,
    altKey: false,
    ...modifiers,
  } as KeyboardEvent;
}

describe('flatten', () => {
  it('numbers every option in order and marks those of a group with its label', () => {
    expect(flatten(ITEMS)).toEqual([
      { value: '', label: 'Any fruit', index: 0 },
      { value: 'lemon', label: 'Lemon', index: 1, group: 'Citrus' },
      { value: 'lime', label: 'Lime', disabled: true, index: 2, group: 'Citrus' },
      { value: 'apple', label: 'Apple', index: 3 },
      { value: 'blueberry', label: 'Blueberry', index: 4, group: 'Berries' },
    ]);
  });

  it('flattens nothing to nothing', () => {
    expect(flatten([])).toEqual([]);
  });
});

describe('sections', () => {
  it('puts consecutive entries of one group, or of none, in one section', () => {
    const result = sections(flatten(ITEMS));
    expect(result.map((section) => [section.group, section.entries.map((e) => e.value)])).toEqual([
      [undefined, ['']],
      ['Citrus', ['lemon', 'lime']],
      [undefined, ['apple']],
      ['Berries', ['blueberry']],
    ]);
  });

  it('starts a new section when a group comes back after another', () => {
    const list: Entry<string>[] = [
      { value: 'a', label: 'A', index: 0, group: 'One' },
      { value: 'b', label: 'B', index: 1, group: 'Two' },
      { value: 'c', label: 'C', index: 2, group: 'One' },
    ];
    expect(sections(list).map((section) => section.group)).toEqual(['One', 'Two', 'One']);
  });

  it('has no sections for no entries', () => {
    expect(sections([])).toEqual([]);
  });
});

describe('typeaheadMatch', () => {
  const list = entries('Apple', 'Banana', 'Blueberry', 'Cherry', 'Blackberry');

  it('finds the first option starting with a typed prefix, from the active one on', () => {
    expect(typeaheadMatch(list, 0, 'bl')?.label).toBe('Blueberry');
    expect(typeaheadMatch(list, 2, 'bl')?.label).toBe('Blueberry');
    expect(typeaheadMatch(list, 3, 'bl')?.label).toBe('Blackberry');
  });

  it('searches from the start when nothing is active', () => {
    expect(typeaheadMatch(list, -1, 'ch')?.label).toBe('Cherry');
  });

  it('steps past the active option when one letter repeats, wrapping at the end', () => {
    expect(typeaheadMatch(list, 1, 'b')?.label).toBe('Blueberry');
    expect(typeaheadMatch(list, 2, 'bb')?.label).toBe('Blackberry');
    expect(typeaheadMatch(list, 4, 'bbb')?.label).toBe('Banana');
    expect(typeaheadMatch(list, -1, 'b')?.label).toBe('Banana');
  });

  it('ignores case', () => {
    expect(typeaheadMatch(list, -1, 'CHE')?.label).toBe('Cherry');
  });

  it('reaches nothing when no option starts with the text', () => {
    expect(typeaheadMatch(list, 0, 'z')).toBeUndefined();
    expect(typeaheadMatch([], -1, 'a')).toBeUndefined();
  });
});

describe('moveTarget', () => {
  it('moves one step with the arrows, stopping at either end', () => {
    expect(moveTarget('ArrowDown', 2, 5)).toBe(3);
    expect(moveTarget('ArrowDown', 4, 5)).toBe(4);
    expect(moveTarget('ArrowDown', -1, 5)).toBe(0);
    expect(moveTarget('ArrowUp', 2, 5)).toBe(1);
    expect(moveTarget('ArrowUp', 0, 5)).toBe(0);
  });

  it('goes to the last option with ArrowUp when nothing is active', () => {
    expect(moveTarget('ArrowUp', -1, 5)).toBe(4);
  });

  it('goes to either end with Home and End', () => {
    expect(moveTarget('Home', 3, 5)).toBe(0);
    expect(moveTarget('End', 0, 5)).toBe(4);
  });

  it('moves ten options with PageDown and PageUp, stopping at either end', () => {
    expect(moveTarget('PageDown', 2, 30)).toBe(12);
    expect(moveTarget('PageDown', 25, 30)).toBe(29);
    expect(moveTarget('PageDown', -1, 30)).toBe(10);
    expect(moveTarget('PageUp', 15, 30)).toBe(5);
    expect(moveTarget('PageUp', 4, 30)).toBe(0);
  });

  it('gives no target for other keys', () => {
    expect(moveTarget('Enter', 1, 5)).toBeNull();
    expect(moveTarget('a', 1, 5)).toBeNull();
  });
});

describe('printable', () => {
  it('accepts one character typed without a modifier, a space included', () => {
    expect(printable(key('a'))).toBe(true);
    expect(printable(key('Ä'))).toBe(true);
    expect(printable(key(' '))).toBe(true);
    expect(printable(key('a', { shiftKey: true }))).toBe(true);
  });

  it('rejects named keys and characters typed with Meta, Control or Alt', () => {
    expect(printable(key('Enter'))).toBe(false);
    expect(printable(key('ArrowDown'))).toBe(false);
    expect(printable(key('a', { metaKey: true }))).toBe(false);
    expect(printable(key('a', { ctrlKey: true }))).toBe(false);
    expect(printable(key('a', { altKey: true }))).toBe(false);
  });
});

describe('OPENING_KEYS', () => {
  it('opens on the chosen option with the arrows, and on either end with Home and End', () => {
    expect(OPENING_KEYS.ArrowDown).toBe('value');
    expect(OPENING_KEYS.ArrowUp).toBe('value');
    expect(OPENING_KEYS.Home).toBe('first');
    expect(OPENING_KEYS.End).toBe('last');
    expect(OPENING_KEYS.Enter).toBeUndefined();
    expect(OPENING_KEYS[' ']).toBeUndefined();
  });
});

describe('menuView', () => {
  const all = flatten(ITEMS);

  it('offers every option and activates the active one when not searchable', () => {
    const view = menuView(all, false, 'lem', 'apple');
    expect(view.matches).toBe(all);
    expect(view.enabled.map((entry) => entry.value)).toEqual(['', 'lemon', 'apple', 'blueberry']);
    expect(view.current?.value).toBe('apple');
    expect(view.position).toBe(2);
  });

  it('filters by a trimmed, case-insensitive query when searchable', () => {
    const view = menuView(all, true, '  L ', null);
    expect(view.matches.map((entry) => entry.value)).toEqual([
      'lemon',
      'lime',
      'apple',
      'blueberry',
    ]);
    expect(view.enabled.map((entry) => entry.value)).toEqual(['lemon', 'apple', 'blueberry']);
  });

  it('offers every option for a blank query', () => {
    expect(menuView(all, true, '   ', null).matches).toBe(all);
  });

  it('activates the first enabled match when the active option is absent or disabled', () => {
    expect(menuView(all, true, 'l', null).current?.value).toBe('lemon');
    expect(menuView(all, true, 'l', 'lime').current?.value).toBe('lemon');
    expect(menuView(all, true, 'apple', 'lemon').current?.value).toBe('apple');
  });

  it('has no active option and position -1 when nothing enabled matches', () => {
    const view = menuView(all, true, 'lime', null);
    expect(view.matches.map((entry) => entry.value)).toEqual(['lime']);
    expect(view.enabled).toEqual([]);
    expect(view.current).toBeUndefined();
    expect(view.position).toBe(-1);
  });
});

describe('startValue', () => {
  const all = flatten(ITEMS);

  it('opens on the chosen option', () => {
    expect(startValue(all, 'apple', 'value')).toBe('apple');
  });

  it('opens on the first enabled option when the chosen one is disabled or absent', () => {
    expect(startValue(all, 'lime', 'value')).toBe('');
    expect(startValue(all, 'pear', 'value')).toBe('');
  });

  it('opens on the first or last enabled option when asked, whatever is chosen', () => {
    expect(startValue(all, 'apple', 'first')).toBe('');
    expect(startValue(all, 'apple', 'last')).toBe('blueberry');
    const disabledLast = flatten([...ITEMS, { value: 'kiwi', label: 'Kiwi', disabled: true }]);
    expect(startValue(disabledLast, '', 'last')).toBe('blueberry');
  });

  it('opens on nothing when no option can be chosen', () => {
    const none = flatten([{ value: 'a', label: 'A', disabled: true }]);
    expect(startValue(none, 'a', 'value')).toBeNull();
    expect(startValue(none, 'a', 'first')).toBeNull();
    expect(startValue(none, 'a', 'last')).toBeNull();
  });
});
