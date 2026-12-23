// @vitest-environment jsdom
import '@testing-library/jest-dom/vitest';
import { act, cleanup, fireEvent, render, screen, waitFor } from '@testing-library/react';
import { afterEach, beforeEach, describe, expect, it, vi } from 'vitest';
import { held } from '@/test/heldRequest';
import { CopyButton } from './CopyButton';

const writeText = vi.fn();
const onCopy = vi.fn();
const copyOf = (text: string) => (
  <CopyButton
    text={text}
    label="Copy the path"
    copiedLabel="Copied"
    said="Path copied"
    onCopy={onCopy}
  />
);

beforeEach(() => {
  writeText.mockReset().mockResolvedValue(undefined);
  onCopy.mockReset();
  vi.stubGlobal('navigator', { ...navigator, clipboard: { writeText } });
});
afterEach(() => {
  cleanup();
  vi.unstubAllGlobals();
});

describe('CopyButton', () => {
  it('confirms in its own place and to a screen reader', async () => {
    render(copyOf('src/a.ts'));
    fireEvent.click(screen.getByRole('button', { name: 'Copy the path' }));
    const button = await screen.findByRole('button', { name: 'Copied' });
    expect(button).toHaveTextContent(/^Copied$/);
    // The words it had still hold its width.
    expect(button.querySelector('.invisible')).toHaveAttribute('data-words', 'Copy the path');
    expect(writeText).toHaveBeenCalledExactlyOnceWith('src/a.ts');
    expect(onCopy).toHaveBeenCalledExactlyOnceWith(true);
    await waitFor(() => expect(screen.getByRole('status')).toHaveTextContent('Path copied'));
  });

  it('confirms nothing where the text could not be copied, and tells its place', async () => {
    writeText.mockRejectedValueOnce(new Error('refused'));
    render(copyOf('src/a.ts'));
    fireEvent.click(screen.getByRole('button'));
    await waitFor(() => expect(onCopy).toHaveBeenCalledExactlyOnceWith(false));
    expect(screen.getByRole('button', { name: 'Copy the path' })).toBeInTheDocument();
    expect(screen.queryByRole('status')).not.toBeInTheDocument();
  });

  it.each(['another text takes its place', 'it is gone'])(
    'says nothing of a copy that ends once %s',
    async (what) => {
      const copying = held<void>();
      writeText.mockReturnValueOnce(copying.promise);
      const view = render(copyOf('src/a.ts'));
      fireEvent.click(screen.getByRole('button'));
      if (what === 'it is gone') view.unmount();
      else view.rerender(copyOf('src/b.ts'));
      await copying.answer();
      expect(onCopy).not.toHaveBeenCalled();
      expect(screen.queryByRole('status')).not.toBeInTheDocument();
      expect(screen.queryByRole('button', { name: 'Copied' })).not.toBeInTheDocument();
    },
  );

  it('offers another text as not copied', async () => {
    const view = render(copyOf('src/a.ts'));
    await act(async () => fireEvent.click(screen.getByRole('button')));
    expect(screen.getByRole('button', { name: 'Copied' })).toBeInTheDocument();
    view.rerender(copyOf('src/b.ts'));
    expect(screen.getByRole('button', { name: 'Copy the path' })).toBeInTheDocument();
  });
});
