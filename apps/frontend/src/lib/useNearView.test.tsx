// @vitest-environment jsdom
import { cleanup, render, screen } from '@testing-library/react';
import { useRef, type ReactNode } from 'react';
import { afterEach, expect, it, vi } from 'vitest';

import { useNearView } from './useNearView';

afterEach(() => {
  cleanup();
  vi.unstubAllGlobals();
});

function Place() {
  const place = useRef<HTMLSpanElement>(null);
  useNearView(place);
  return <span ref={place} />;
}

/** What each place the page renders is measured against. */
function rootsOf(page: ReactNode) {
  const roots: (Element | Document | null | undefined)[] = [];
  vi.stubGlobal(
    'IntersectionObserver',
    class {
      constructor(_callback: IntersectionObserverCallback, options?: IntersectionObserverInit) {
        roots.push(options?.root);
      }
      observe() {}
      disconnect() {}
    },
  );
  render(page);
  return roots;
}

it('measures against what the document scrolls in, not the box of its table', () => {
  const roots = rootsOf(
    <div data-testid="document" style={{ overflowY: 'auto' }}>
      <div style={{ overflowX: 'auto', overflowY: 'auto' }}>
        <table>
          <tbody>
            <tr>
              <td>
                <Place />
              </td>
            </tr>
          </tbody>
        </table>
      </div>
    </div>,
  );

  expect(roots).toEqual([screen.getByTestId('document')]);
});

it('stays with a panel whose content still fits, as the page behind it may not hold it', () => {
  const roots = rootsOf(
    <main style={{ overflowY: 'auto' }}>
      <aside style={{ position: 'fixed' }}>
        <div data-testid="panel" style={{ overflowY: 'auto' }}>
          <Place />
        </div>
      </aside>
    </main>,
  );

  expect(roots).toEqual([screen.getByTestId('panel')]);
});
