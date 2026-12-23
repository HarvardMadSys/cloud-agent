// @vitest-environment jsdom
import { cleanup, render } from '@testing-library/react';
import { afterEach, beforeEach, describe, expect, it, vi } from 'vitest';
import { glideAround, GlideOnChange } from '@/lib/glide';
import { DisclosedChange, Disclosing, DisclosingSlot } from './Disclosing';

vi.mock('@/lib/glide', async (original) => ({
  ...(await original<typeof import('@/lib/glide')>()),
  glideAround: vi.fn(),
  arriveInOrder: vi.fn(),
  GlideOnChange: vi.fn(() => null),
}));

const glide = vi.mocked(glideAround);

beforeEach(() => {
  glide.mockClear();
  vi.stubGlobal(
    'ResizeObserver',
    class {
      observe() {}
      disconnect() {}
    },
  );
  // jsdom lays nothing out: what is not hidden counts as drawn.
  vi.spyOn(Element.prototype, 'getClientRects').mockImplementation(function (this: Element) {
    return (this.closest('[hidden]') ? [] : [new DOMRect(0, 0, 10, 10)]) as unknown as DOMRectList;
  });
});
afterEach(() => {
  cleanup();
  vi.restoreAllMocks();
  vi.unstubAllGlobals();
});

function Row({ open, inner = false }: { open: boolean; inner?: boolean }) {
  return (
    <Disclosing as="li" open={open} className="row">
      <div data-disclosure-body="" id="outer" hidden={!open}>
        <Disclosing open={inner}>
          {inner ? <div data-disclosure-body="" id="inner" /> : null}
        </Disclosing>
      </div>
    </Disclosing>
  );
}

describe('Disclosing', () => {
  it('moves nothing until its section opens or closes', () => {
    const view = render(<Row open />);
    view.rerender(<Row open />);
    expect(glide).not.toHaveBeenCalled();
    expect(view.container.querySelector('li.row')).not.toBeNull();
  });

  it('names the section that is closing, and none as it opens', () => {
    const view = render(<Row open={false} />);
    view.rerender(<Row open />);
    expect(glide).toHaveBeenLastCalledWith(view.container.querySelector('li'), { closing: [] });
    const section = view.container.querySelector('#outer');
    view.rerender(<Row open={false} />);
    expect(glide).toHaveBeenLastCalledWith(view.container.querySelector('li'), {
      closing: [section],
    });
  });

  it('leaves a section inside another to its own holder', () => {
    const view = render(<Row open inner />);
    const outer = view.container.querySelector('#outer');
    const inner = view.container.querySelector('#inner');
    view.rerender(<Row open={false} inner />);
    expect(glide).toHaveBeenCalledExactlyOnceWith(expect.anything(), { closing: [outer] });
    view.rerender(<Row open inner />);
    glide.mockClear();
    view.rerender(<Row open />);
    expect(glide).toHaveBeenCalledExactlyOnceWith(outer?.firstElementChild, { closing: [inner] });
  });

  it('does not take the copy of a section that is fading out for an open one', () => {
    const view = render(<Row open={false} />);
    const ghost = document.createElement('div');
    ghost.setAttribute('data-exit-ghost', '');
    ghost.innerHTML = '<div data-disclosure-body=""></div>';
    view.container.querySelector('li')!.append(ghost);
    view.rerender(<Row open />);
    expect(glide).toHaveBeenLastCalledWith(expect.anything(), { closing: [] });
  });

  it('moves what is under the row, not only what is in it, as its content comes', () => {
    const view = render(
      <ul>
        <Disclosing as="li" open>
          <div data-disclosure-body="">
            <DisclosedChange on={0} />
          </div>
        </Disclosing>
        <li />
      </ul>,
    );
    const [{ on, target, within }] = vi.mocked(GlideOnChange).mock.lastCall!;
    expect(on).toBe(0);
    expect(target.current).toBe(view.container.querySelector('li'));
    // As far as the page goes: a list inside another would hold still what is under the outer one.
    expect(within).toBeUndefined();
  });

  it('keeps a slot’s place while it is empty', () => {
    const view = render(<DisclosingSlot>{null}</DisclosingSlot>);
    const slot = view.container.firstElementChild!;
    expect(slot.childElementCount).toBe(0);
    view.rerender(
      <DisclosingSlot>
        <form />
      </DisclosingSlot>,
    );
    expect(view.container.firstElementChild).toBe(slot);
    expect(slot.querySelector('[data-disclosure-body] > form')).not.toBeNull();
    expect(glide).toHaveBeenCalledOnce();
  });
});
