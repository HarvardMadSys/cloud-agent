// @vitest-environment jsdom
import { afterEach, describe, expect, it, vi } from 'vitest';

import { assignRef, menuName } from './menuParts';

afterEach(() => {
  document.body.replaceChildren();
});

function field(html: string): HTMLInputElement {
  document.body.innerHTML = html;
  const input = document.querySelector('input');
  if (!input) throw new Error('The markup has no input.');
  return input;
}

describe('menuName', () => {
  it("names the menu by an aria-label, over the control's labels", () => {
    const input = field('<label for="f">Model</label><input id="f" />');
    expect(menuName(input, 'Pick a model')).toBe('Pick a model');
  });

  it("names the menu by the control's labels, trimmed and joined in order", () => {
    const input = field('<label for="f"> Model </label><label>Fallback <input id="f" /></label>');
    expect(menuName(input)).toBe('Model Fallback');
  });

  it('keeps an empty aria-label, which a label does not replace', () => {
    const input = field('<label for="f">Model</label><input id="f" />');
    expect(menuName(input, '')).toBe('');
  });

  it('has no name for a control without labels or with only blank ones', () => {
    expect(menuName(field('<input />'))).toBeUndefined();
    expect(menuName(field('<label for="f">  </label><input id="f" />'))).toBeUndefined();
  });
});

describe('assignRef', () => {
  it('calls a callback ref with the node', () => {
    const node = document.createElement('input');
    const ref = vi.fn();
    assignRef(ref, node);
    assignRef(ref, null);
    expect(ref.mock.calls).toEqual([[node], [null]]);
  });

  it('sets an object ref to the node', () => {
    const node = document.createElement('input');
    const ref: { current: HTMLInputElement | null } = { current: null };
    assignRef(ref, node);
    expect(ref.current).toBe(node);
    assignRef(ref, null);
    expect(ref.current).toBeNull();
  });

  it('does nothing without a ref', () => {
    expect(() => assignRef(null, document.createElement('input'))).not.toThrow();
  });
});
