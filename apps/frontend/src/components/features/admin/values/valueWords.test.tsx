// @vitest-environment jsdom
// Every word that the parts for changing values say comes from the provider, so that a page in
// another language is in that language throughout.
import '@testing-library/jest-dom/vitest';
import { act, cleanup, fireEvent, render, screen, within } from '@testing-library/react';
import type { ReactNode } from 'react';
import toast from 'react-hot-toast';
import { afterEach, expect, it } from 'vitest';

import './editingTestHelpers';
import { Editor, field, saver } from './editorTestFixture';
import { ENGLISH_REVIEW_WORDS } from './reviewWords';
import { SettingRow } from './SettingRow';
import type { SaveOutcome, SettingField } from './types';
import { ENGLISH_VALUE_WORDS, ValueWordsProvider } from './valueWords';

afterEach(() => {
  act(() => toast.remove());
  cleanup();
});

/** `words`, with «» around everything they say. */
function marked<Words extends object>(words: Words): Words {
  const said = Object.entries(words).map(([name, word]: [string, unknown]) => {
    if (typeof word === 'string') return [name, `«${word}»`];
    if (typeof word === 'function') return [name, (...given: unknown[]) => `«${word(...given)}»`];
    return [name, word && marked(word)];
  });
  return Object.fromEntries(said) as Words;
}
const WORDS = marked(ENGLISH_VALUE_WORDS);
const REVIEW = marked(ENGLISH_REVIEW_WORDS);

const FIELDS: SettingField[] = [
  field('r1', 'number', { label: 'F1', default: 4, minimum: 1, maximum: 100, appliesTo: 'A1' }),
  field('r2', 'number', { label: 'F2', default: 3, minimum: 2 }),
  field('r3', 'longText', { label: 'F3', maximumLength: 20 }),
  field('r4', 'secret', { label: 'F4', sentTo: ['r3'], minimumBytes: 9 }),
  field('r5', 'secret', { label: 'F5', creates: true }),
  field('r6', 'boolean', { label: 'F6', default: true }),
  field('r7', 'choice', { label: 'F7', choices: [{ value: 'C1', label: 'C1' }], default: 'C1' }),
  field('r8', 'text', { label: 'F8' }),
].map((one) => ({ ...one, path: ['P1', 'P2'] }));

const inWords = (children: ReactNode) => (
  <ValueWordsProvider words={WORDS} review={REVIEW}>
    {children}
  </ValueWordsProvider>
);
const editor = (answers: SaveOutcome[] = [], everyServer = {}) => {
  const server = saver(answers);
  const draw = (fields: SettingField[]) =>
    inWords(
      <Editor
        fields={fields}
        initial={{ r1: 6, r4: true, r7: '' }}
        everyServer={everyServer}
        server={server}
        takesNote
      />,
    );
  const { rerender } = render(draw(FIELDS));
  return { hold: (fields: SettingField[]) => rerender(draw(fields)) };
};

const SAID = ['aria-label', 'placeholder', 'title', 'data-saving'];

/** What the page says that is not in «». The names above have no two letters in a row. */
function leftInEnglish(): string[] {
  const walker = document.createTreeWalker(document.body, NodeFilter.SHOW_ELEMENT);
  const all: string[] = [];
  while (walker.nextNode()) {
    const element = walker.currentNode as HTMLElement;
    const own = [...element.childNodes].filter((node) => node.nodeType === Node.TEXT_NODE);
    all.push(own.map((node) => node.textContent).join(''));
    all.push(...SAID.map((name) => element.getAttribute(name) ?? ''));
  }
  return all.filter((said) => {
    let rest = said;
    while (/«[^«»]*»/.test(rest)) rest = rest.replace(/«[^«»]*»/g, '');
    // The (i) names itself, keys have one name, and the fixture has a button.
    return /[A-Za-z]{2}/.test(rest.replace(/^About |^Ctrl Enter$|^Somebody else saves$/, ''));
  });
}

const box = (key: string) => document.getElementById(`control-${key}`)!;
const type = (key: string, value: string) => fireEvent.change(box(key), { target: { value } });
const press = (name: string) => fireEvent.click(screen.getAllByRole('button', { name }).at(-1)!);

it('in the rows, what they refuse, and the bar', async () => {
  editor([], { r1: 9, r2: 5 });
  expect(leftInEnglish()).toEqual([]);
  fireEvent.click(screen.getByRole('button', { name: 'About F1' }));
  await screen.findByRole('dialog', { name: 'About F1' });
  expect(leftInEnglish()).toEqual([]);
  fireEvent.click(box('r4'));
  for (const typed of ['', 'z', '0']) {
    type('r1', typed);
    type('r2', typed);
    expect(leftInEnglish()).toEqual([]);
  }
  type('r2', '7.5');
  type('r3', '1'.repeat(21));
  type('r4', '1');
  fireEvent.click(box('r6'));
  expect(leftInEnglish()).toEqual([]);
});

it('of a value that is not in use yet', async () => {
  const nothing = () => {};
  const id = 'control-r1';
  const row = { field: FIELDS[0], value: 8, everyServer: 6, own: true, inUse: 6, id };
  render(inWords(<SettingRow {...row} onChange={nothing} onUndo={nothing} />));
  expect(leftInEnglish()).toEqual([]);
  fireEvent.click(screen.getByRole('button', { name: 'About F1' }));
  const about = await screen.findByRole('dialog', { name: 'About F1' });
  expect(about).toHaveTextContent('«In use now»');
  expect(leftInEnglish()).toEqual([]);
});

it('of a change whose setting is gone', () => {
  const { hold } = editor();
  type('r1', '8');
  hold(FIELDS.slice(1));
  expect(screen.getByText(/will not be saved/)).toBeVisible();
  expect(leftInEnglish()).toEqual([]);
});

it('in the review, and what somebody else has changed', async () => {
  const at = { document: 'settings', revision: 2 };
  editor([
    {
      conflicts: [
        { ...at, key: 'r1', value: 7 },
        { ...at, key: 'r2', value: 9, by: 'B1', at: '2026-12-01T00:00:00Z' },
        { ...at, key: 'r3', value: '' },
        { ...at, key: 'r4', value: true, destinations: [{ key: 'r3', value: '2', by: 'B1' }] },
      ],
    },
  ]);
  type('r1', '8');
  type('r2', '8');
  type('r3', '1');
  fireEvent.click(box('r4'));
  type('r4', '123456789');
  fireEvent.click(box('r6'));
  press('«Review»');
  const review = await screen.findByRole('dialog');
  expect(leftInEnglish()).toEqual([]);
  fireEvent.click(within(review).getByRole('button', { name: '«Save»' }));
  await screen.findAllByRole('button', { name: '«Keep mine»' });
  expect(leftInEnglish()).toEqual([]);
});

it.each([
  ['Changed back', []],
  [
    'Not changed back',
    [{ conflicts: [{ document: 'settings', key: 'r1', value: 7, revision: 3 }] }],
  ],
  ['Undo: ', [{ failed: '1', lost: true, look: async () => null }]],
] satisfies [string, SaveOutcome[]][])('in what Undo says: %s', async (said, answers) => {
  const kept = { key: 'r1', previous: 6 };
  const cut = { key: 'r8', previous: null, cut: { start: 'x', length: 900 } };
  const saved = [{ document: 'settings', revision: 2, replaced: [kept, cut] }];
  editor([{ saved }, ...answers]);
  type('r1', '8');
  type('r8', '1');
  press('«Review»');
  const review = await screen.findByRole('dialog');
  fireEvent.click(within(review).getByRole('button', { name: '«Save»' }));
  await screen.findByText(/leaves out/);
  expect(leftInEnglish()).toEqual([]);
  press('«Undo»');
  await screen.findByText(new RegExp(`«${said}`));
  expect(leftInEnglish()).toEqual([]);
});

it('in what is discarded, and the question before leaving', async () => {
  editor();
  type('r1', '8');
  press('«Discard»');
  await screen.findByText(/discarded/);
  expect(leftInEnglish()).toEqual([]);
  type('r1', '8');
  const link = document.createElement('a');
  link.href = '/elsewhere';
  document.body.append(link);
  fireEvent.click(link);
  await screen.findByRole('dialog', { name: '«Leave without saving?»' });
  expect(leftInEnglish()).toEqual([]);
  link.remove();
});
