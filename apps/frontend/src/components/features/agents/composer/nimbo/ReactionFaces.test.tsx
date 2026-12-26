// @vitest-environment jsdom
import '@testing-library/jest-dom/vitest';
import { cleanup, render, waitFor } from '@testing-library/react';
import { renderToStaticMarkup } from 'react-dom/server';
import { afterEach, expect, it } from 'vitest';
import { NimboArt, type ReactionMood } from './NimboArt';
import { NIMBO_PROPS } from './props';
import { ReactionFace, ReactionMarks } from './ReactionFaces';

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

it('is calm until the face of a reaction has come, and then wears it', async () => {
  const { container } = render(<NimboArt mood="confused" />);
  // The calm mouth, then the question beside the curl.
  expect(container.querySelector('path[d="M56 63q4 4 8 0"]')).toBeInTheDocument();
  await waitFor(() => expect(container.querySelector('.ui-nimbo-question')).toBeInTheDocument());
  expect(container.querySelector('path[d="M56 63q4 4 8 0"]')).not.toBeInTheDocument();
});

it('holds its curl up when amazed and lets it droop when sad', () => {
  const curl = (mood?: ReactionMood) =>
    render(<NimboArt mood={mood} />)
      .container.querySelector('.ui-nimbo-body path')
      ?.getAttribute('d');
  const curls = [curl(), curl('amazed'), curl('sad')];
  expect(new Set(curls).size).toBe(3);
  expect(curl('busy')).toBe(curls[0]);
});

it('wears what the registry has under a name, and nothing under an unknown one', async () => {
  expect(Object.keys(NIMBO_PROPS)).toContain('flower');
  const { container, rerender } = render(<NimboArt wears="flower" />);
  await waitFor(() => expect(container.querySelector('.ui-nimbo-flower')).toBeInTheDocument());
  // In its body, so that it moves with it.
  expect(container.querySelector('.ui-nimbo-body .ui-nimbo-flower')).toBeInTheDocument();
  rerender(<NimboArt wears="no such thing" />);
  expect(container.querySelector('.ui-nimbo-flower')).not.toBeInTheDocument();
});
