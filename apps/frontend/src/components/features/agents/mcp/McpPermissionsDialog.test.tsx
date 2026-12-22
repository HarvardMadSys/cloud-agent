// @vitest-environment jsdom
import '@testing-library/jest-dom/vitest';

import {
  act,
  cleanup,
  fireEvent,
  render,
  renderHook,
  screen,
  within,
} from '@testing-library/react';
import { useRef, useState } from 'react';
import { afterEach, beforeAll, describe, expect, it, vi } from 'vitest';

import { DeferredMcpSessionPanel } from './DeferredMcpSessionPanel';
import { McpPermissionsDialog, useMcpPermissionsDialog } from './McpPermissionsDialog';
import { press } from '@/test/heldRequest';

vi.mock('./McpSessionPanel', () => ({
  McpSessionPanel: ({ jobId, threadId }: { jobId: string; threadId: string }) => (
    <p>
      panel {jobId} {threadId}
    </p>
  ),
}));

// The button that opens the dialog has asked for its panel.
beforeAll(() => DeferredMcpSessionPanel.load());
afterEach(cleanup);

describe('McpPermissionsDialog', () => {
  it("shows the conversation's per-tool permissions, and says nothing asks first", () => {
    render(<McpPermissionsDialog jobId="job-1" threadId="thread-1" onClose={() => {}} />);
    const dialog = screen.getByRole('dialog', { name: 'Tool permissions' });
    expect(dialog).toHaveAccessibleDescription(
      'Agents call these tools without asking. Deny a tool to keep the agent from calling it.',
    );
    expect(within(dialog).getByText('panel job-1 thread-1')).toBeInTheDocument();
  });

  it('closes from its button and from Escape', () => {
    const onClose = vi.fn();
    render(<McpPermissionsDialog jobId="job-1" threadId="thread-1" onClose={onClose} />);
    const dialog = screen.getByRole('dialog', { name: 'Tool permissions' });
    fireEvent.click(within(dialog).getByRole('button', { name: 'Close' }));
    expect(onClose).toHaveBeenCalledTimes(1);
    fireEvent.keyDown(dialog, { key: 'Escape' });
    expect(onClose).toHaveBeenCalledTimes(2);
  });

  it('is opened by the composer once the conversation has a thread', () => {
    expect(renderHook(() => useMcpPermissionsDialog({ id: 'job-1' })).result.current.open).toBe(
      undefined,
    );
    const { result } = renderHook(() =>
      useMcpPermissionsDialog({ id: 'job-1', threadId: 'thread-1' }),
    );
    expect(result.current.dialog).toBeNull();
    act(() => result.current.open?.());
    render(<>{result.current.dialog}</>);
    const dialog = screen.getByRole('dialog', { name: 'Tool permissions' });
    fireEvent.click(within(dialog).getByRole('button', { name: 'Close' }));
    expect(result.current.dialog).toBeNull();
  });

  it('gives focus to the box it is told to when it closes, since the menu that opened it is gone', () => {
    function Composer() {
      const box = useRef<HTMLTextAreaElement>(null);
      const [menu, setMenu] = useState(true);
      const permissions = useMcpPermissionsDialog({ id: 'job-1', threadId: 'thread-1' }, box);
      return (
        <>
          <textarea ref={box} aria-label="Message" />
          {menu ? (
            <button
              type="button"
              onClick={() => {
                setMenu(false);
                permissions.open?.();
              }}
            >
              Tool permissions…
            </button>
          ) : null}
          {permissions.dialog}
        </>
      );
    }
    render(<Composer />);
    const item = screen.getByRole('button', { name: 'Tool permissions…' });
    press(item);
    const dialog = screen.getByRole('dialog', { name: 'Tool permissions' });
    fireEvent.keyDown(dialog, { key: 'Escape' });

    expect(screen.queryByRole('dialog')).toBeNull();
    expect(screen.getByRole('textbox', { name: 'Message' })).toHaveFocus();
  });
});
