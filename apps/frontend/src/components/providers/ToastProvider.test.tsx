// @vitest-environment jsdom
import { act, cleanup, fireEvent, render, screen } from '@testing-library/react';
import toast from 'react-hot-toast';
import { afterEach, beforeEach, describe, expect, it, vi } from 'vitest';
import { UI_DURATION_EXIT_MS } from '@/lib/motion';
import { raise } from '@/lib/topLayer';
import { ToastProvider } from './ToastProvider';

vi.mock('@/lib/topLayer', () => ({ raise: vi.fn(() => () => {}) }));

const pass = (ms: number) => act(async () => vi.advanceTimersByTimeAsync(ms));
const shell = (text: string) => screen.getByText(text).closest<HTMLElement>('.ui-toast')!;

beforeEach(() => vi.useFakeTimers());
afterEach(async () => {
  act(() => toast.remove());
  cleanup();
  document.body.replaceChildren();
  vi.useRealTimers();
});

describe('ToastProvider', () => {
  it('shows a toast in the app’s shell, fades it, then takes it out', async () => {
    render(<ToastProvider />);
    act(() => void toast.success('Saved'));
    expect(shell('Saved').dataset.state).toBe('shown');
    expect(screen.getByRole('status').textContent).toBe('Saved');
    await pass(4000);
    expect(shell('Saved').dataset.state).toBe('leaving');
    await pass(UI_DURATION_EXIT_MS);
    expect(screen.queryByText('Saved')).toBeNull();
  });

  it('leaves a custom toast its own look, in the same place and motion', () => {
    render(<ToastProvider />);
    act(() => void toast.custom(<button type="button">Undo</button>));
    const custom = shell('Undo');
    expect(custom.className).toBe('ui-toast');
    expect(custom.dataset.state).toBe('shown');
  });

  it('stands under a task’s header', () => {
    const workspace = document.createElement('div');
    workspace.id = 'agents-workspace';
    const header = document.createElement('header');
    header.className = 'agent-conversation-header';
    header.getBoundingClientRect = () => new DOMRect(0, 0, 900, 86);
    workspace.append(header);
    document.body.append(workspace);
    render(<ToastProvider />);
    act(() => void toast.error('Failed'));
    const place = shell('Failed').parentElement!;
    expect(place.style.transform).toBe('translateY(94px)');
  });

  it('stands under the app’s bar where the task list has taken the page’s place', () => {
    const row = document.createElement('div');
    row.getBoundingClientRect = () => new DOMRect(0, 52, 390, 748);
    row.innerHTML = '<main id="agents-workspace" hidden></main>';
    document.body.append(row);
    render(<ToastProvider />);
    act(() => void toast.error('Failed'));
    expect(shell('Failed').parentElement!.style.transform).toBe('translateY(68px)');
  });

  it('keeps progress until its end takes its place, which then has the usual time', async () => {
    render(<ToastProvider />);
    let id = '';
    act(() => void (id = toast.loading('Exporting')));
    await pass(60_000);
    expect(shell('Exporting').dataset.state).toBe('shown');
    act(() => void toast.error('Failed', { id }));
    await pass(3900);
    expect(shell('Failed').dataset.state).toBe('shown');
    await pass(100);
    await pass(UI_DURATION_EXIT_MS);
    expect(screen.queryByText('Failed')).toBeNull();
  });

  it('goes over what is open when a toast comes, and stays where it is when one goes', async () => {
    render(<ToastProvider />);
    vi.mocked(raise).mockClear();
    act(() => void toast.success('Older', { duration: 9000 }));
    act(() => void toast.success('Newer'));
    expect(raise).toHaveBeenCalledTimes(2);
    // A menu opened now is over both, also once the newer one has gone.
    await pass(4000);
    await pass(UI_DURATION_EXIT_MS);
    expect(screen.queryByText('Newer')).toBeNull();
    expect(screen.getByText('Older')).toBeTruthy();
    expect(raise).toHaveBeenCalledTimes(2);
    act(() => void toast.success('Last'));
    expect(raise).toHaveBeenCalledTimes(3);
  });

  it('keeps toasts while the pointer is on one, and lets them go after', async () => {
    const { container } = render(<ToastProvider />);
    // jsdom has no pointer: the list says whether it is hovered.
    let hovered = true;
    const list = container.querySelector('[data-toasts]')!;
    vi.spyOn(list, 'matches').mockImplementation(() => hovered);
    act(() => void toast.success('Saved'));
    await act(async () => void fireEvent.pointerOver(shell('Saved')));
    await pass(10_000);
    expect(shell('Saved').dataset.state).toBe('shown');
    hovered = false;
    await act(async () => void fireEvent.pointerOut(shell('Saved')));
    await pass(3900);
    expect(shell('Saved').dataset.state).toBe('shown');
    await pass(100);
    await pass(UI_DURATION_EXIT_MS);
    expect(screen.queryByText('Saved')).toBeNull();
  });

  it('gives a toast shown again as focus leaves it its own time, and no more', async () => {
    render(<ToastProvider />);
    const show = (duration: number) => act(() => void toast.success(body, { id: 'one', duration }));
    const body = () => (
      <button type="button" onFocus={() => show(Infinity)} onBlur={() => show(8000)}>
        Undo
      </button>
    );
    show(8000);
    await act(async () => screen.getByText('Undo').focus());
    await pass(30_000);
    expect(shell('Undo').dataset.state).toBe('shown');
    await act(async () => screen.getByText('Undo').blur());
    await pass(7900);
    expect(shell('Undo').dataset.state).toBe('shown');
    await pass(100);
    await pass(UI_DURATION_EXIT_MS);
    expect(screen.queryByText('Undo')).toBeNull();
  });
});
