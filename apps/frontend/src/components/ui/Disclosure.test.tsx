// @vitest-environment jsdom
import '@testing-library/jest-dom/vitest';
import { cleanup, fireEvent, render, screen } from '@testing-library/react';
import { afterEach, beforeEach, describe, expect, it, vi } from 'vitest';
import { glideAround } from '@/lib/glide';

import { Disclosure } from './Disclosure';

vi.mock('@/lib/glide', async (original) => ({
  ...(await original<typeof import('@/lib/glide')>()),
  glideAround: vi.fn(),
  arriveInOrder: vi.fn(),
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
});
afterEach(() => {
  cleanup();
  vi.unstubAllGlobals();
});

const details = () => screen.getByText('Raw record').closest('details')!;
const press = () => fireEvent.click(screen.getByText('Raw record'));

describe('Disclosure', () => {
  it('is a <details> with the shared chevron that a press opens and closes, sliding', () => {
    render(<Disclosure summary="Raw record">Body</Disclosure>);
    expect(details()).not.toHaveAttribute('open');
    expect(details().querySelector('summary [data-disclosure-chevron]')).not.toBeNull();
    press();
    expect(details()).toHaveAttribute('open');
    expect(glide).toHaveBeenLastCalledWith(details(), expect.anything());
    press();
    expect(details()).not.toHaveAttribute('open');
    expect(glide).toHaveBeenCalledTimes(2);
  });

  it('follows a change of `open`, and leaves a press alone until then', () => {
    const view = (open: boolean) => (
      <Disclosure summary="Raw record" open={open}>
        Body
      </Disclosure>
    );
    const { rerender } = render(view(false));
    press();
    rerender(view(false));
    expect(details()).toHaveAttribute('open');
    press();
    glide.mockClear();
    rerender(view(true));
    expect(details()).toHaveAttribute('open');
    expect(glide).toHaveBeenCalledOnce();
  });

  it('leaves the state to a caller that holds it, also when the browser opens it', () => {
    const onOpenChange = vi.fn();
    render(
      <Disclosure summary="Raw record" open={false} onOpenChange={onOpenChange}>
        Body
      </Disclosure>,
    );
    press();
    expect(onOpenChange).toHaveBeenCalledExactlyOnceWith(true);
    expect(details()).not.toHaveAttribute('open');
    onOpenChange.mockClear();
    details().open = true;
    fireEvent(details(), new Event('toggle'));
    expect(onOpenChange).toHaveBeenCalledWith(true);
  });

  it('stays as it is while held', () => {
    const onOpenChange = vi.fn();
    render(
      <Disclosure summary="Raw record" open held onOpenChange={onOpenChange}>
        Body
      </Disclosure>,
    );
    press();
    expect(details()).toHaveAttribute('open');
    expect(onOpenChange).not.toHaveBeenCalled();
    expect(details().querySelector('summary')).toHaveAttribute('aria-disabled', 'true');
  });
});
