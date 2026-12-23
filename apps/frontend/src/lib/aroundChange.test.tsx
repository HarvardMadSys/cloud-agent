// @vitest-environment jsdom
import { cleanup, render } from '@testing-library/react';
import { afterEach, describe, expect, it, vi } from 'vitest';
import { AroundChange } from './aroundChange';

afterEach(cleanup);

function Page({ on, after }: { on: string | null; after?: (seen: string) => void }) {
  return (
    <>
      <AroundChange on={on} before={() => document.querySelector('p')!.textContent} after={after} />
      <p>{on ?? 'none'}</p>
    </>
  );
}

describe('AroundChange', () => {
  it('looks before a change and answers after it, whether or not something is named', () => {
    const after = vi.fn((_seen: string) => document.querySelector('p')!.textContent);
    const { rerender } = render(<Page on={null} after={after} />);
    rerender(<Page on={null} after={after} />);
    expect(after).not.toHaveBeenCalled();
    rerender(<Page on="a" after={after} />);
    rerender(<Page on={null} after={after} />);
    expect(after.mock.calls).toEqual([['none'], ['a']]);
    expect(after.mock.results.map(({ value }) => value)).toEqual(['a', 'none']);
  });

  it('needs nothing after the change', () => {
    const { rerender, container } = render(<Page on="a" />);
    rerender(<Page on="b" />);
    expect(container.textContent).toBe('b');
  });
});
