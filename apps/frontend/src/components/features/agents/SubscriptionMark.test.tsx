// @vitest-environment jsdom
import { cleanup, render } from '@testing-library/react';
import { afterEach, expect, it } from 'vitest';

import { SubscriptionMark } from './SubscriptionMark';

afterEach(cleanup);

const SUBSCRIPTIONS = ['antigravity', 'claude-code', 'codex', 'grok', 'muse'];

it('draws a logo of its own for every agent that runs on a subscription', () => {
  const drawn = (runtime: string) => render(<SubscriptionMark runtime={runtime} />).container;
  const person = drawn('').innerHTML;
  const logos = SUBSCRIPTIONS.map((runtime) => drawn(runtime).innerHTML);

  expect(logos).not.toContain(person);
  expect(new Set(logos).size).toBe(SUBSCRIPTIONS.length);
});

it('keeps the colours of two Antigravity logos on one page apart', () => {
  const { container } = render(
    <>
      <SubscriptionMark runtime="antigravity" />
      <SubscriptionMark runtime="antigravity" />
    </>,
  );

  const ids = [...container.querySelectorAll('[id]')].map((element) => element.id);
  const used = [...container.innerHTML.matchAll(/url\(#([^)]+)\)/g)].map(([, id]) => id);
  expect(new Set(ids).size).toBe(ids.length);
  expect([...used].sort()).toEqual([...ids].sort());
});
