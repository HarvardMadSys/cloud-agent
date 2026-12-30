// @vitest-environment jsdom
import '@testing-library/jest-dom/vitest';
import { createRef } from 'react';
import { act, cleanup, render, screen } from '@testing-library/react';
import { afterEach, expect, it, vi } from 'vitest';
import { LocaleProvider } from '@/components/providers/LocaleProvider';
import { setModelSetup, type ModelSetup } from '../../models/modelSetup';
import { LANDS_MS } from './Nimbo';
import { NimboOnBox } from './NimboOnBox';

const notice = vi.hoisted(() => ({ shown: false }));
vi.mock('../SubscriptionMode', () => ({ useModelNotice: () => notice.shown }));

afterEach(() => {
  cleanup();
  vi.useRealTimers();
});

it.each([
  ['nothing', {}, false, true],
  ['the notice that GitHub is unavailable', { locked: true }, false, false],
  ['the notice of no repositories', { noRepositories: true }, false, false],
  ['the notice about models', {}, true, false],
])('with %s over the box, Nimbo is there: %#', (_name, props, shown, there) => {
  notice.shown = shown;
  render(
    <LocaleProvider>
      <NimboOnBox
        locked={false}
        noRepositories={false}
        config={null}
        modes={{ mode: 'models' }}
        taskBox={createRef()}
        cheering={false}
        {...props}
      />
    </LocaleProvider>,
  );
  expect(screen.queryAllByRole('button', { name: 'Play with Nimbo' })).toHaveLength(there ? 1 : 0);
});

const SETUP: ModelSetup = {
  createsAccount: true,
  progress: { stage: 'models', models: [], saved: ['m1'] },
  done: false,
  focus: false,
};

it.each([
  ['drops onto its seat once the models are set up', true, true],
  ['is just there again after a setup that failed', false, false],
])('%s', (_name, done, lands) => {
  vi.useFakeTimers();
  const box = createRef<HTMLTextAreaElement>();
  const drawn = () => (
    <LocaleProvider>
      <NimboOnBox
        locked={false}
        noRepositories={false}
        config={null}
        modes={{ mode: 'models' }}
        taskBox={box}
        cheering={false}
      />
    </LocaleProvider>
  );
  const nimbo = () => screen.queryByRole('button', { name: 'Play with Nimbo' });
  notice.shown = true;
  setModelSetup({ setup: SETUP });
  const { rerender } = render(drawn());
  act(() => setModelSetup({ setup: { ...SETUP, done } }));
  expect(nimbo()).toBeNull();
  // The notice can stay a moment longer than the setup it tells of.
  act(() => setModelSetup({}));
  notice.shown = false;
  rerender(drawn());
  expect(nimbo()!.hasAttribute('data-landing')).toBe(lands);
  act(() => void vi.advanceTimersByTime(LANDS_MS));
  expect(nimbo()).not.toHaveAttribute('data-landing');
});
