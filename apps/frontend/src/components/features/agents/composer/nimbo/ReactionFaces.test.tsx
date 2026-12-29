// @vitest-environment jsdom
import '@testing-library/jest-dom/vitest';
import { cleanup, render, waitFor } from '@testing-library/react';
import { renderToStaticMarkup } from 'react-dom/server';
import { afterEach, expect, it } from 'vitest';
import { NimboArt, type ReactionMood } from './NimboArt';
import { NIMBO_PROPS } from './props';
import { reactionArt } from './reactionArt';
import { ReactionFace, ReactionMarks } from './ReactionFaces';
// Loaded on first use: here before the first test, so that no wait includes it.
import './props/flower';
import './props/nightcap';
import './props/papers';

afterEach(cleanup);

const MOODS: ReactionMood[] = ['confused', 'amazed', 'busy', 'sad'];
const drawn = (mood: ReactionMood) =>
  renderToStaticMarkup(
    <svg>
      <ReactionFace mood={mood} />
      <ReactionMarks mood={mood} />
    </svg>,
  );

it('draws a face of its own for each reaction, with no broken number in it', () => {
  const faces = MOODS.map(drawn);
  expect(new Set(faces).size).toBe(MOODS.length);
  for (const face of faces) {
    expect(face).toMatch(/<(path|circle)/);
    expect(face).not.toMatch(/NaN|undefined/);
  }
});

it.each([
  ['confused', 'question'],
  ['busy', 'sweat'],
  ['busy', 'ticks'],
] as const)('%s comes with its %s', (mood, mark) => {
  expect(drawn(mood)).toContain(`ui-nimbo-${mark}`);
});

it('looks about when it is amazed or confused or busy, and down when it is sad', () => {
  for (const mood of ['confused', 'amazed', 'busy'] as const) {
    expect(drawn(mood)).toContain('ui-nimbo-eyes');
  }
  expect(drawn('sad')).not.toContain('ui-nimbo-eyes');
});

const art = (mood?: ReactionMood, wears?: string) => (
  <NimboArt mood={mood} extras={reactionArt(mood, wears)} />
);

it('has its calm face for a reaction whose drawing it was not handed', () => {
  const calm = 'path[d="M56 63q4 4 8 0"]';
  const { container, rerender } = render(<NimboArt mood="confused" />);
  expect(container.querySelector(calm)).toBeInTheDocument();
  rerender(art('confused'));
  expect(container.querySelector('.ui-nimbo-question')).toBeInTheDocument();
  expect(container.querySelector(calm)).not.toBeInTheDocument();
});

it('holds its curl up when amazed and lets it droop when sad', () => {
  const curl = (mood?: ReactionMood) =>
    render(art(mood)).container.querySelector('.ui-nimbo-body path')?.getAttribute('d');
  const curls = [curl(), curl('amazed'), curl('sad')];
  expect(new Set(curls).size).toBe(3);
  expect(curl('busy')).toBe(curls[0]);
});

it('wears what the registry has under a name, and nothing under an unknown one', async () => {
  expect(Object.keys(NIMBO_PROPS)).toContain('flower');
  const { container, rerender } = render(art(undefined, 'flower'));
  await waitFor(() => expect(container.querySelector('.ui-nimbo-flower')).toBeInTheDocument());
  // In its body, so that it moves with it.
  expect(container.querySelector('.ui-nimbo-body .ui-nimbo-flower')).toBeInTheDocument();
  rerender(art(undefined, 'no such thing'));
  expect(container.querySelector('.ui-nimbo-flower')).not.toBeInTheDocument();
});

it('wears a hat together with something else, each of them once', async () => {
  const { container } = render(art('busy', 'nightcap+papers'));
  // Each comes from a file of its own, in either order.
  await waitFor(() => {
    expect(container.querySelector('.ui-nimbo-nightcap')).toBeInTheDocument();
    expect(container.querySelector('.ui-nimbo-papers')).toBeInTheDocument();
  });
  expect(container.querySelectorAll('.ui-nimbo-body .ui-nimbo-nightcap')).toHaveLength(1);
  // A name that is no prop, also one every object has, draws nothing.
  expect(reactionArt(undefined, 'constructor+no such thing')).toBeUndefined();
});
