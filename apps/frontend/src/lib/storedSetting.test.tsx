// @vitest-environment jsdom

import '@testing-library/jest-dom/vitest';
import { act, cleanup, render, renderHook, screen } from '@testing-library/react';
import { renderToString } from 'react-dom/server';
import { afterEach, beforeEach, describe, expect, it, vi } from 'vitest';

import { accountSetting, browserSetting } from './storedSetting';

const { storageKey, useSetting } = accountSetting(
  'test.list.',
  (saved): string[] => (saved ? saved.split(',') : []),
  (list) => list.join(','),
);
const useSize = browserSetting(
  'test.size',
  (saved) => (saved === 'large' ? 'large' : 'small'),
  (size) => size,
);

beforeEach(() => localStorage.clear());
afterEach(() => {
  cleanup();
  vi.restoreAllMocks();
});

describe('a setting per account', () => {
  it('draws the stored choice first, not the default', () => {
    localStorage.setItem(storageKey('alice'), 'a,b');
    const drawn = vi.fn();
    renderHook(() => drawn(useSetting('alice')[0]));
    expect(drawn.mock.calls[0]).toEqual([['a', 'b']]);
  });

  it('takes over what the server drew without a mismatch', () => {
    localStorage.setItem(storageKey('alice'), 'a,b');
    const List = () => <p>{useSetting('alice')[0].join(' ') || 'none'}</p>;
    const errors = vi.spyOn(console, 'error');
    const container = document.createElement('div');
    document.body.append(container);
    container.innerHTML = renderToString(<List />);
    expect(container.textContent).toBe('none');
    render(<List />, { container, hydrate: true });
    expect(screen.getByText('a b')).toBeInTheDocument();
    expect(errors).not.toHaveBeenCalled();
    container.remove();
  });

  it('stores nothing for a change that hands back what it was given', () => {
    const { result } = renderHook(() => useSetting('alice'));
    act(() => result.current[1]((list) => list));
    expect(localStorage.getItem(storageKey('alice'))).toBeNull();
    act(() => result.current[1]((list) => [...list, 'a']));
    expect(localStorage.getItem(storageKey('alice'))).toBe('a');
  });
});

describe('a setting for everyone in this browser', () => {
  it('starts from the stored choice and stores the next one', () => {
    localStorage.setItem('test.size', 'large');
    const { result } = renderHook(() => useSize());
    expect(result.current[0]).toBe('large');
    act(() => result.current[1]('small'));
    expect(result.current[0]).toBe('small');
    expect(localStorage.getItem('test.size')).toBe('small');
  });

  it('keeps a choice the browser will not store for the rest of the visit', () => {
    vi.spyOn(Storage.prototype, 'setItem').mockImplementation(() => {
      throw new Error('blocked');
    });
    const first = renderHook(() => useSize());
    act(() => first.result.current[1]('large'));
    first.unmount();
    expect(renderHook(() => useSize()).result.current[0]).toBe('large');
  });
});
