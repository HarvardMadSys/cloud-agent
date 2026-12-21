// @vitest-environment jsdom
import '@testing-library/jest-dom/vitest';

import { cleanup, fireEvent, render, screen } from '@testing-library/react';
import { afterEach, expect, it, vi } from 'vitest';

import { useViewKeys } from './singleKeys';

afterEach(cleanup);

const show = vi.fn();
function Page() {
  useViewKeys(show);
  return (
    <>
      <button type="button">Outside</button>
      <textarea aria-label="Message" />
      <div role="dialog" aria-modal="true">
        <button type="button">In a dialog</button>
      </div>
      <div id="job-workspace-pane">
        <button type="button">In the workspace</button>
      </div>
    </>
  );
}

it('shows a view for 1, 2 and 3, outside fields, dialogs and the workspace', () => {
  render(<Page />);
  const outside = screen.getByRole('button', { name: 'Outside' });
  for (const key of ['1', '2', '3']) fireEvent.keyDown(outside, { key });
  expect(show.mock.calls).toEqual([['chat'], ['trajectory'], ['context']]);

  show.mockClear();
  fireEvent.keyDown(screen.getByRole('textbox'), { key: '1' });
  fireEvent.keyDown(screen.getByRole('button', { name: 'In a dialog' }), { key: '1' });
  fireEvent.keyDown(screen.getByRole('button', { name: 'In the workspace' }), { key: '1' });
  fireEvent.keyDown(outside, { key: '1', ctrlKey: true });
  fireEvent.keyDown(outside, { key: '1', repeat: true });
  fireEvent.keyDown(outside, { key: '4' });
  expect(show).not.toHaveBeenCalled();
});
