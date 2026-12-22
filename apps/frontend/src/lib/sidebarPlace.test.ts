// @vitest-environment jsdom
import { afterEach, describe, expect, it, vi } from 'vitest';
import {
  SIDEBAR_COLLAPSED_STORAGE_KEY,
  SIDEBAR_WIDTH_STORAGE_KEY,
  sidebarBootScript,
} from './sidebarPlace';

const root = document.documentElement;

function boot(windowWidth = 1280) {
  window.innerWidth = windowWidth;
  // eslint-disable-next-line no-eval
  eval(sidebarBootScript());
  return {
    folded: root.getAttribute('data-sidebar') === 'collapsed',
    width: root.style.getPropertyValue('--agents-sidebar-width'),
  };
}

afterEach(() => {
  vi.restoreAllMocks();
  localStorage.clear();
  root.removeAttribute('data-sidebar');
  root.style.removeProperty('--agents-sidebar-width');
});

describe('sidebarBootScript', () => {
  it('leaves a browser that kept nothing at the defaults', () => {
    expect(boot()).toEqual({ folded: false, width: '' });
  });

  it('puts the kept fold and width on the document', () => {
    localStorage.setItem(SIDEBAR_COLLAPSED_STORAGE_KEY, '1');
    localStorage.setItem(SIDEBAR_WIDTH_STORAGE_KEY, '360');
    expect(boot()).toEqual({ folded: true, width: '360px' });
    root.removeAttribute('data-sidebar');
    localStorage.setItem(SIDEBAR_COLLAPSED_STORAGE_KEY, '0');
    expect(boot().folded).toBe(false);
  });

  it.each([
    ['100', 1280, '180px'],
    ['900', 2000, '520px'],
    ['500', 800, '320px'],
    ['400', 300, '180px'],
  ])('clamps %s in a window %i wide as the list does', (kept, windowWidth, width) => {
    localStorage.setItem(SIDEBAR_WIDTH_STORAGE_KEY, kept);
    expect(boot(windowWidth).width).toBe(width);
  });

  it.each(['wide', '', '-20', 'NaN'])('ignores a kept width of %j', (kept) => {
    localStorage.setItem(SIDEBAR_WIDTH_STORAGE_KEY, kept);
    expect(boot().width).toBe('');
  });

  it('does not throw when storage is unavailable', () => {
    vi.spyOn(Storage.prototype, 'getItem').mockImplementation(() => {
      throw new Error('blocked');
    });
    expect(() => boot()).not.toThrow();
  });
});
