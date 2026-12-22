// @vitest-environment jsdom
import '@testing-library/jest-dom/vitest';

import { act, cleanup, fireEvent, render, screen, waitFor } from '@testing-library/react';
import toast from 'react-hot-toast';
import { afterEach, beforeEach, describe, expect, it, vi } from 'vitest';
import { CopyTextButton } from './StepDetailParts';
import { StepLinkButton } from './StepLinkButton';
import type { TrajectoryStep } from './trajectorySteps';

const button = (text: string) => <CopyTextButton text={() => text} what="Input" label="Copy" />;
const step = (key: string) => ({ key, jobId: 'source', turnNo: 1 }) as TrajectoryStep;

describe('copying from a step', () => {
  let writeText: ReturnType<typeof vi.fn>;
  beforeEach(() => {
    writeText = vi.fn().mockResolvedValue(undefined);
    vi.stubGlobal('navigator', { ...navigator, clipboard: { writeText } });
  });
  afterEach(() => {
    cleanup();
    vi.unstubAllGlobals();
    vi.restoreAllMocks();
  });

  it('is confirmed on the button and to a screen reader, without a toast', async () => {
    const success = vi.spyOn(toast, 'success');
    render(button('npm test'));
    fireEvent.click(screen.getByRole('button', { name: 'Copy' }));
    expect(await screen.findByRole('button', { name: 'Copied' })).toBeInTheDocument();
    expect(writeText).toHaveBeenCalledWith('npm test');
    expect(await screen.findByText('Input copied')).toHaveAttribute('role', 'status');
    expect(success).not.toHaveBeenCalled();
  });

  it('does not say so of another step that takes its place', async () => {
    const view = render(button('npm test'));
    fireEvent.click(screen.getByRole('button', { name: 'Copy' }));
    await screen.findByRole('button', { name: 'Copied' });
    view.rerender(button('npm run build'));
    expect(await screen.findByRole('button', { name: 'Copy' })).toBeInTheDocument();
  });

  it('says in a toast that the text could not be copied', async () => {
    writeText.mockRejectedValueOnce(new Error());
    const error = vi.spyOn(toast, 'error').mockReturnValue('id');
    render(button('npm test'));
    fireEvent.click(screen.getByRole('button', { name: 'Copy' }));
    await waitFor(() => expect(error).toHaveBeenCalledWith('Could not copy the input'));
    expect(screen.getByRole('button', { name: 'Copy' })).toBeInTheDocument();
  });

  it('turns the link icon of the step into a check, for that step only', async () => {
    const view = render(<StepLinkButton step={step('tool:a')} />);
    const link = screen.getByRole('button', { name: 'Copy link to step' });
    await act(async () => fireEvent.click(link));
    expect(link.querySelector('[data-copied]')).not.toBeNull();
    view.rerender(<StepLinkButton step={step('tool:b')} />);
    expect(link.querySelector('[data-copied]')).toBeNull();
  });
});
