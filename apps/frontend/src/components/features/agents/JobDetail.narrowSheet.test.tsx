// @vitest-environment jsdom
import { stopAnswer } from '@/test/stopAnswer';
import { answerQueue } from '@/test/jobDetailPage';
import { displayJob } from '@/test/displayJob';
import '@testing-library/jest-dom/vitest';

import { act, cleanup, fireEvent, render, screen, waitFor, within } from '@testing-library/react';
import { afterEach, beforeEach, describe, expect, it, vi } from 'vitest';

import { cancelAgentJob, getAgentJobFiles } from '@/lib/api/agents';
import { JobDetail } from './JobDetail';
import { workspaceDirectory } from '@/test/workspace';

answerQueue('ajob_sheet', 'running');

/** A run still working, so an Escape that reaches the page would stop it. */
const RUNNING = displayJob({
  id: 'ajob_sheet',
  title: 'Write the schema notes',
  prompt: 'Write the schema notes',
  state: 'running',
});

const NARROW = 'not all and (min-width: 1024px)';

function windowWidth(narrow: boolean) {
  const listeners = new Set<() => void>();
  const state = { narrow };
  vi.stubGlobal(
    'matchMedia',
    vi.fn((query: string) => ({
      get matches() {
        return query === NARROW && state.narrow;
      },
      media: query,
      onchange: null,
      addListener: vi.fn(),
      removeListener: vi.fn(),
      addEventListener: (_type: string, listener: () => void) => listeners.add(listener),
      removeEventListener: (_type: string, listener: () => void) => listeners.delete(listener),
      dispatchEvent: vi.fn(),
    })),
  );
  return (next: boolean) =>
    act(() => {
      state.narrow = next;
      for (const listener of listeners) listener();
    });
}

const scrim = () => document.querySelector<HTMLElement>('[data-sheet-scrim]');

/** The header's hidden controls are inert of their own (`HeaderSlot`). */
const madeInert = () =>
  [...document.querySelectorAll('[inert]')].filter(
    (element) => !element.parentElement?.matches('.agent-conversation-slot[data-shown="false"]'),
  );

beforeEach(() => {
  vi.mocked(cancelAgentJob).mockReset().mockResolvedValue(stopAnswer('ajob_sheet'));
  vi.mocked(getAgentJobFiles).mockReset().mockResolvedValue(workspaceDirectory());
});

afterEach(() => {
  cleanup();
  vi.unstubAllGlobals();
  localStorage.clear();
});

function openSheet() {
  render(<JobDetail job={RUNNING} />);
  const toggle = screen.getByRole('button', { name: 'Open workspace' });
  toggle.focus();
  fireEvent.click(toggle);
  return { toggle, sheet: screen.getByRole('dialog', { name: 'Task workspace' }) };
}

describe('the workspace on a narrow screen', () => {
  it('opens as a sheet over the conversation, which keeps its view underneath', () => {
    windowWidth(true);
    const { toggle, sheet } = openSheet();

    expect(sheet).toHaveAttribute('aria-modal', 'true');
    expect(sheet).toHaveClass('max-lg:fixed', 'max-sm:w-full');
    expect(within(sheet).getByRole('tab', { name: /^Git/ })).toHaveFocus();
    const transcript = screen.getByRole('region', { name: 'Task progress' });
    expect(transcript).not.toHaveClass('hidden');
    expect(transcript.closest('[inert]')).not.toBeNull();
    expect(toggle.closest('[inert]')).not.toBeNull();
    const views = toggle.closest('header')!.querySelector('nav[aria-label="Run views"]')!;
    expect(within(views as HTMLElement).getByText('chat')).toHaveAttribute('aria-current', 'page');
    expect(scrim()).not.toBeNull();
    expect(scrim()!.closest('[inert]')).toBeNull();
    expect(within(sheet).queryByRole('button', { name: 'Back to chat' })).toBeNull();
    expect(within(sheet).getByRole('button', { name: 'Close sidebar' })).toBeInTheDocument();
  });

  it('closes on Escape and gives focus back to its button, stopping nothing', async () => {
    windowWidth(true);
    const { toggle, sheet } = openSheet();

    fireEvent.keyDown(within(sheet).getByRole('tab', { name: /^Git/ }), { key: 'Escape' });

    expect(sheet).toHaveAttribute('hidden');
    expect(madeInert()).toEqual([]);
    expect(scrim()).toBeNull();
    await waitFor(() => expect(toggle).toHaveFocus());
    await new Promise((resolve) => setTimeout(resolve, 0));
    expect(cancelAgentJob).not.toHaveBeenCalled();
  });

  it('closes from the dimmed page, and from an Escape pressed outside it', async () => {
    windowWidth(true);
    const { toggle, sheet } = openSheet();

    fireEvent.click(scrim()!);
    expect(sheet).toHaveAttribute('hidden');
    await waitFor(() => expect(toggle).toHaveFocus());

    fireEvent.click(toggle);
    expect(sheet).not.toHaveAttribute('hidden');
    // After a click on text that takes no focus, the key comes from the page.
    (document.activeElement as HTMLElement).blur();
    fireEvent.keyDown(document.body, { key: 'Escape' });

    expect(sheet).toHaveAttribute('hidden');
    await new Promise((resolve) => setTimeout(resolve, 0));
    expect(cancelAgentJob).not.toHaveBeenCalled();
    fireEvent.keyDown(document.body, { key: 'Escape' });
    await waitFor(() => expect(cancelAgentJob).toHaveBeenCalledTimes(1));
  });

  it('takes the workspace shortcut from inside the sheet', () => {
    windowWidth(true);
    const { sheet } = openSheet();

    fireEvent.keyDown(within(sheet).getByRole('tab', { name: /^Git/ }), {
      key: 'j',
      code: 'KeyJ',
      ctrlKey: true,
    });

    expect(sheet).toHaveAttribute('hidden');
  });

  it('moves beside the conversation when the window widens, and back over it when it narrows', () => {
    const resize = windowWidth(true);
    const { sheet } = openSheet();

    resize(false);

    expect(screen.getByRole('region', { name: 'Task workspace' })).toBe(sheet);
    expect(sheet).not.toHaveAttribute('aria-modal');
    expect(madeInert()).toEqual([]);
    expect(scrim()).toBeNull();

    resize(true);

    expect(screen.getByRole('dialog', { name: 'Task workspace' })).toBe(sheet);
    expect(screen.getByRole('region', { name: 'Task progress' }).closest('[inert]')).not.toBeNull();
    expect(sheet.contains(document.activeElement)).toBe(true);
  });
});

describe('the workspace on a wide screen', () => {
  it('stays a region beside the conversation, with nothing behind it made inert', () => {
    windowWidth(false);
    render(<JobDetail job={RUNNING} />);
    fireEvent.click(screen.getByRole('button', { name: 'Open workspace' }));

    const workspace = screen.getByRole('region', { name: 'Task workspace' });
    expect(workspace).not.toHaveAttribute('aria-modal');
    expect(workspace).not.toHaveAttribute('tabindex');
    expect(madeInert()).toEqual([]);
    expect(scrim()).toBeNull();
  });
});
