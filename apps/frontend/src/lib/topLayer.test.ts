// @vitest-environment jsdom
import { afterEach, beforeEach, describe, expect, it, vi } from 'vitest';
import { keepRaised, raise } from './topLayer';

/** Stands in for the top layer, which jsdom does not have: what is drawn in it, lowest first. */
let layer: Element[] = [];

const parts = () => layer.map(({ id }) => id);

function add(id: string): HTMLElement {
  const element = document.createElement('div');
  element.id = id;
  document.body.append(element);
  return element;
}

/** Moves `element` as React does, which takes it out of the page and so out of the top layer. */
function move(element: HTMLElement) {
  document.body.prepend(element);
  layer = layer.filter((one) => one !== element);
}

beforeEach(() => {
  layer = [];
  const matches = Element.prototype.matches;
  vi.spyOn(Element.prototype, 'matches').mockImplementation(function (this: Element, selector) {
    return selector === ':popover-open' ? layer.includes(this) : matches.call(this, selector);
  });
  Object.assign(HTMLElement.prototype, {
    showPopover(this: HTMLElement) {
      if (!this.isConnected || layer.includes(this)) throw new Error('InvalidStateError');
      layer.push(this);
    },
    getAnimations: () => [],
    hidePopover(this: HTMLElement) {
      layer = layer.filter((one) => one !== this);
    },
  });
});

afterEach(() => {
  vi.restoreAllMocks();
  document.body.replaceChildren();
  for (const name of ['showPopover', 'hidePopover', 'getAnimations']) {
    delete (HTMLElement.prototype as unknown as Record<string, unknown>)[name];
  }
});

describe('raise', () => {
  it('puts what is raised last over the rest, also when it was raised before', () => {
    const [menu, toasts] = [add('menu'), add('toasts')];
    raise(toasts);
    const lower = raise(menu);
    expect(parts()).toEqual(['toasts', 'menu']);
    raise(toasts);
    expect(parts()).toEqual(['menu', 'toasts']);
    lower();
    expect(parts()).toEqual(['toasts']);
  });

  it('leaves the element alone where the browser has no top layer', () => {
    delete (HTMLElement.prototype as unknown as { showPopover?: unknown }).showPopover;
    const menu = add('menu');
    raise(menu)();
    expect(menu.hasAttribute('popover')).toBe(false);
  });
});

describe('keepRaised', () => {
  it('raises again what was moved in the page, under what was over it', () => {
    const [toasts, menu, tip] = [add('toasts'), add('menu'), add('tip')];
    [toasts, menu, tip].forEach(raise);
    move(menu);
    expect(parts()).toEqual(['toasts', 'tip']);
    keepRaised();
    expect(parts()).toEqual(['toasts', 'menu', 'tip']);
  });

  it('touches nothing while all of it is raised', () => {
    [add('menu'), add('tip')].forEach(raise);
    const show = vi.spyOn(HTMLElement.prototype, 'showPopover');
    keepRaised();
    expect(show).not.toHaveBeenCalled();
  });

  it('leaves out what was lowered or has left the page', () => {
    const [menu, tip] = [add('menu'), add('tip')];
    const lower = raise(menu);
    raise(tip);
    lower();
    tip.remove();
    layer = [];
    keepRaised();
    expect(parts()).toEqual([]);
  });
});
