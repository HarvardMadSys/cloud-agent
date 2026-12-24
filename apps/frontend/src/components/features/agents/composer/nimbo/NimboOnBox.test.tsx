// @vitest-environment jsdom
import '@testing-library/jest-dom/vitest';
import { createRef } from 'react';
import { cleanup, render, screen } from '@testing-library/react';
import { afterEach, expect, it, vi } from 'vitest';
import { LocaleProvider } from '@/components/providers/LocaleProvider';
import { NimboOnBox } from './NimboOnBox';

const notice = vi.hoisted(() => ({ shown: false }));
vi.mock('../SubscriptionMode', () => ({ useModelNotice: () => notice.shown }));

afterEach(cleanup);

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
