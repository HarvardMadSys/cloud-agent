// @vitest-environment jsdom
import '@testing-library/jest-dom/vitest';
import { act, cleanup, fireEvent, render, screen, waitFor, within } from '@testing-library/react';
import type { ComponentProps } from 'react';
import { afterEach, beforeAll, describe, expect, it, vi } from 'vitest';
import { loadPopupParts } from '@/test/popupParts';
import { PlusSheetButton } from './DeferredPlusSheet';

type Props = ComponentProps<typeof PlusSheetButton>;

beforeAll(async () => {
  await loadPopupParts();
  await import('./PlusSheet');
});
afterEach(cleanup);

const mcp = { choices: [], loading: false, error: null, count: 2, reload() {}, toggle() {} };

async function open(props: Partial<Props> = {}) {
  let modelButton: HTMLButtonElement | null = null;
  const view = render(
    <>
      <textarea aria-label="Message" />
      <PlusSheetButton
        onFiles={() => {}}
        onOpen={() => {}}
        disabled={false}
        onOpenSkills={() => {}}
        skillSummary="3"
        onOpenGoal={() => {}}
        mcp={mcp}
        model={null}
        reasoning={null}
        onOpenOptions={() => {}}
        modelRef={(element) => {
          modelButton = element;
        }}
        {...props}
      />
    </>,
  );
  await act(async () => {
    fireEvent.click(screen.getByRole('button', { name: 'Add to message' }));
  });
  await screen.findByRole('button', { name: /^Skills/ });
  return { ...view, modelButton: () => modelButton };
}

describe('the + sheet', () => {
  it('says what the message has: skills and MCP servers by their number', async () => {
    await open();
    expect(screen.getByRole('button', { name: /^Skills/ })).toHaveTextContent('3');
    expect(screen.getByRole('button', { name: /^MCP servers/ })).toHaveTextContent('2');
  });

  it('gives a row no page to open while MCP servers are blocked, and says why', async () => {
    await open({ mcpBlockedReason: 'This agent takes no MCP servers' });
    const row = screen.getByRole('button', { name: /^MCP servers/ });
    expect(row).toHaveTextContent('This agent takes no MCP servers');
    expect(row).toHaveAttribute('aria-disabled', 'true');
    fireEvent.click(row);
    expect(screen.queryByRole('button', { name: 'Back' })).toBeNull();
  });

  it('acts only once it is gone, so that what a row opens can take the focus', async () => {
    const onOpenGoal = vi.fn(() => {
      expect(screen.queryByRole('dialog')).toBeNull();
      screen.getByRole('textbox', { name: 'Message' }).focus();
    });
    await open({ onOpenGoal });
    fireEvent.click(screen.getByRole('button', { name: 'Goal' }));
    await waitFor(() => expect(onOpenGoal).toHaveBeenCalledTimes(1));
    expect(screen.getByRole('textbox', { name: 'Message' })).toHaveFocus();
  });

  it('hands on the files the picker returned', async () => {
    const onFiles = vi.fn();
    const { container } = await open({ onFiles });
    const picker = container.querySelector<HTMLInputElement>('input[type=file]')!;
    const click = vi.spyOn(picker, 'click');
    fireEvent.click(screen.getByRole('button', { name: 'Photo or file' }));
    expect(click).toHaveBeenCalledTimes(1);
    expect(screen.queryByRole('dialog')).toBeNull();
    const file = new File(['a'], 'a.txt');
    fireEvent.change(picker, { target: { files: [file] } });
    expect(onFiles).toHaveBeenCalledWith([file]);
  });

  it('goes back to the row a page was opened from, and opens at its first page again', async () => {
    await open();
    fireEvent.click(screen.getByRole('button', { name: /^MCP servers/ }));
    const back = screen.getByRole('button', { name: 'Back' });
    expect(back).toHaveFocus();
    fireEvent.click(back);
    expect(screen.getByRole('button', { name: /^MCP servers/ })).toHaveFocus();
    fireEvent.click(screen.getByRole('button', { name: /^MCP servers/ }));
    fireEvent.click(
      within(screen.getByRole('dialog', { name: 'MCP servers' })).getByRole('button', {
        name: 'Close',
      }),
    );
    fireEvent.click(screen.getByRole('button', { name: 'Add to message' }));
    expect(screen.getByRole('dialog', { name: 'Add to message' })).toBeVisible();
  });
});
