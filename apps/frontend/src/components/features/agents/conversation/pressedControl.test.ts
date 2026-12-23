// @vitest-environment jsdom
import { afterEach, expect, it, vi } from 'vitest';
import { pressedControl } from './pressedControl';

const under = vi.hoisted(() => ({ nodes: [] as Element[] }));
vi.mock('@/lib/glide', () => ({ standingUnder: () => under.nodes }));

afterEach(() => {
  document.body.innerHTML = '';
  under.nodes = [];
});

/** What a press on `on` is for, with `beneath` drawn under it. */
function pressed(html: string, on: string, ...beneath: string[]) {
  document.body.innerHTML = html;
  const find = (id: string) => document.getElementById(id)!;
  under.nodes = beneath.map(find);
  let control: Element | null = null;
  document.body.addEventListener(
    'pointerdown',
    (event) => {
      control = pressedControl(event as PointerEvent);
    },
    { once: true },
  );
  find(on).dispatchEvent(new MouseEvent('pointerdown', { bubbles: true }));
  return (control as Element | null)?.id;
}

const PAGE = `
  <button id="step" aria-expanded="false"><b id="title">Read parser.ts</b></button>
  <details><summary id="more">More</summary></details>
  <button id="copy" class="opacity-0">Copy</button>
  <p id="reply">Done. <a id="link" href="#x"><i id="word">See</i></a></p>`;

it('is the control that holds what was pressed', () => {
  expect(pressed(PAGE, 'title')).toBe('step');
  expect(pressed(PAGE, 'copy')).toBe('copy');
  expect(pressed(PAGE, 'word', 'step')).toBe('link');
});

it('is the row that opens under the words of a reply on its way', () => {
  expect(pressed(PAGE, 'reply', 'title', 'step')).toBe('step');
  expect(pressed(PAGE, 'reply', 'more')).toBe('more');
});

it('is nothing where the words cover no such row', () => {
  expect(pressed(PAGE, 'reply')).toBeUndefined();
  // It may be there without showing, and it does something at once.
  expect(pressed(PAGE, 'reply', 'copy')).toBeUndefined();
});
