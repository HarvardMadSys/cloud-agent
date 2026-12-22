// @vitest-environment jsdom
import { act, cleanup, render, screen } from '@testing-library/react';
import toast from 'react-hot-toast';
import { afterEach, beforeEach, describe, expect, it, vi } from 'vitest';
import { UI_DURATION_EXIT_MS } from '@/lib/motion';
import { ToastProvider } from './ToastProvider';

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

  it('keeps toasts while one has the focus, and lets them go after', async () => {
    render(<ToastProvider />);
    act(() => void toast.custom(<button type="button">Undo</button>));
    await act(async () => screen.getByText('Undo').focus());
    await pass(10_000);
    expect(shell('Undo').dataset.state).toBe('shown');
    await act(async () => screen.getByText('Undo').blur());
    await pass(4000);
    await pass(UI_DURATION_EXIT_MS);
    expect(screen.queryByText('Undo')).toBeNull();
  });
});
