// What `look.screens.ts` reads of a page: its HTML in a form that two runs can be compared by, and
// the controls that open something over it.
import type { Locator, Page, Request } from '@playwright/test';
import { expect } from './network-change';

/** An age counted on `performance.now()`, which a page's fixed clock leaves running. */
export const RUNNING_AGE = /\d+s old/;

/**
 * The page's elements, one to a line: attributes in order, classes in order and what a reader has
 * chosen or typed, which attributes do not say. An id React made up counts the components drawn
 * before it, so ids are numbered as they appear. Scripts and styles are left out.
 */
export function html(page: Page) {
  return page.evaluate((age) => {
    const lines: string[] = [];
    const ids = new Map<string, number>();
    const numbered = (id: string) => {
      if (!ids.has(id)) ids.set(id, ids.size + 1);
      return `_r_${ids.get(id)}_`;
    };
    const write = (node: Node, depth: number) => {
      const indent = ' '.repeat(depth);
      if (node instanceof Text) {
        // A space beside an element shows; how many there are does not.
        const text = node.data.replace(/^\s+|\s+$/g, ' ').replace(age, 's old');
        if (text) lines.push(indent + JSON.stringify(text));
        return;
      }
      if (!(node instanceof Element) || node.matches('script, style, link')) return;
      const attributes = new Map(
        Array.from(node.attributes, ({ name, value }) => [
          name,
          name === 'class' ? [...new Set(value.trim().split(/\s+/))].sort().join(' ') : value,
        ]),
      );
      if (node instanceof HTMLInputElement && node.checked) attributes.set('checked', '');
      if (node instanceof HTMLInputElement || node instanceof HTMLTextAreaElement)
        attributes.set('value', node.value);
      if (node === document.activeElement && node !== document.body) attributes.set('focused', '');
      const written = [...attributes]
        .sort(([a], [b]) => (a < b ? -1 : 1))
        .map(([name, value]) => ` ${name}=${JSON.stringify(value.replace(/_r_\w+?_/g, numbered))}`);
      lines.push(`${indent}<${node.localName}${written.join('')}>`);
      for (const child of node.childNodes) write(child, depth + 1);
    };
    write(document.documentElement, 0);
    return `${lines.join('\n')}\n`;
  }, RUNNING_AGE);
}

/** The page's requests under way, without the streams, which stay open. */
export function requestsOf(page: Page) {
  const open = new Set<Request>();
  page.on('request', (request) => {
    if (!/\/(stream|changes|terminals\/open)(\?|$)/.test(request.url())) open.add(request);
  });
  const done = (request: Request) => open.delete(request);
  page.on('requestfinished', done);
  page.on('requestfailed', done);
  return open;
}

/** The page's HTML once nothing moves, loads or changes any more. */
export async function settled(page: Page, requests: ReadonlySet<Request>) {
  let last = '';
  let same = 0;
  await expect
    .poll(
      async () => {
        const { moving, leaving } = await page.evaluate(() => ({
          moving: document
            .getAnimations()
            .filter(
              ({ playState, effect }) =>
                playState === 'running' && effect?.getComputedTiming().endTime !== Infinity,
            )
            .map(({ effect }) => (effect as KeyframeEffect).target?.className),
          // On a busy machine a copy that has faded out is in the page for a while longer.
          leaving: Array.from(
            document.querySelectorAll('[data-exit-ghost]'),
            (copy) => copy.className,
          ),
        }));
        const now = await html(page);
        const changed = now !== last;
        last = now;
        same = changed || moving.length || leaving.length || requests.size ? 0 : same + 1;
        if (requests.size) return `loads ${Array.from(requests, (one) => one.url()).join(', ')}`;
        if (moving.length) return `moves ${moving.join(', ')}`;
        if (leaving.length) return `keeps the copy ${leaving.join(', ')}`;
        return same < 3 ? 'changes' : 'rests';
      },
      { message: 'the page comes to rest', intervals: [100], timeout: 20_000 },
    )
    .toBe('rests');
  return last;
}

interface Opener {
  name: string;
  control: Locator;
}

const OPENERS = '[aria-haspopup]:not([aria-haspopup="false"]), [role="combobox"]';

/**
 * The controls in `within` that open a menu, a dialog or a list, by name. The rows of a list have
 * the same ones, so the first in each place of a row stands for all.
 */
export async function openers(within: Locator): Promise<Opener[]> {
  const all = within.locator(OPENERS);
  const found = await all.evaluateAll((nodes, selector) => {
    const known = new Map<Element, Set<string>>();
    return nodes.flatMap((node, index) => {
      const { left, right } = node.getBoundingClientRect();
      // A phone's task list waits beside the page.
      if (!node.checkVisibility({ visibilityProperty: true }) || right <= 0 || left >= innerWidth)
        return [];
      if (node.matches(':disabled, [aria-disabled="true"], [inert] *')) return [];
      const row = node.closest('tr, li, [role="row"], [role="listitem"]');
      if (row?.parentElement) {
        const kinds = known.get(row.parentElement) ?? new Set();
        known.set(row.parentElement, kinds);
        const place = [...row.querySelectorAll(selector)].indexOf(node);
        const kind = `${place} ${node.localName} ${node.className}`;
        if (kinds.has(kind)) return [];
        kinds.add(kind);
      }
      const name = node.getAttribute('aria-label') ?? node.textContent ?? '';
      return [{ index, name }];
    });
  }, OPENERS);
  return found.map(({ index, name }) => ({ name, control: all.nth(index) }));
}
