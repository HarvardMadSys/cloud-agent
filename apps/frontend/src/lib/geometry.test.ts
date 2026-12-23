// @vitest-environment jsdom
import { afterEach, beforeEach, describe, expect, it, vi } from 'vitest';
import { menuOpenIn, placeIn, scrollerOf, translationOf } from './geometry';

const get = (id: string) => document.getElementById(id)!;

beforeEach(() => {
  document.body.innerHTML = `
    <div id="page" style="overflow-y: auto">
      <ul id="list" style="overflow-y: hidden"><li id="row"><button aria-haspopup="menu"></button></li></ul>
    </div>
    <p id="outside"></p>`;
});
afterEach(() => {
  vi.restoreAllMocks();
  vi.unstubAllGlobals();
});

describe('scrollerOf', () => {
  it('is the nearest element that scrolls, and null where only the page does', () => {
    expect(scrollerOf(get('row'))).toBe(get('page'));
    expect(scrollerOf(get('page'))).toBeNull();
    expect(scrollerOf(get('outside'))).toBeNull();
  });
});

describe('placeIn', () => {
  it('adds the offsets up to the host, and has no place for what is not laid out in it', () => {
    const parents = new Map([
      [get('row'), get('list')],
      [get('list'), get('page')],
    ]);
    const proto = HTMLElement.prototype;
    vi.spyOn(proto, 'offsetParent', 'get').mockImplementation(function (this: HTMLElement) {
      return parents.get(this) ?? null;
    });
    vi.spyOn(proto, 'offsetTop', 'get').mockReturnValue(10);
    vi.spyOn(proto, 'offsetLeft', 'get').mockReturnValue(3);
    vi.spyOn(proto, 'offsetWidth', 'get').mockReturnValue(200);
    expect(placeIn(get('page'), get('row'))).toEqual({ top: 20, left: 6, width: 200 });
    expect(placeIn(get('outside'), get('row'))).toBeNull();
  });
});

describe('translationOf', () => {
  it('reads how far an element is moved, and nothing from one that is not', () => {
    vi.stubGlobal(
      'DOMMatrixReadOnly',
      class {
        e = 12;
        f = -4;
      },
    );
    expect(translationOf(get('row'))).toEqual({ x: 0, y: 0 });
    get('row').style.transform = 'translate(12px, -4px)';
    expect(translationOf(get('row'))).toEqual({ x: 12, y: -4 });
  });
});

describe('menuOpenIn', () => {
  it('finds the button of an open menu', () => {
    expect(menuOpenIn(get('list'))).toBe(false);
    get('row').firstElementChild!.setAttribute('aria-expanded', 'true');
    expect(menuOpenIn(get('list'))).toBe(true);
  });
});
