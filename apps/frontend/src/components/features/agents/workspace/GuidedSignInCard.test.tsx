// @vitest-environment jsdom
import '@testing-library/jest-dom/vitest';

import { cleanup, fireEvent, render, screen, waitFor } from '@testing-library/react';
import { afterEach, expect, it, vi } from 'vitest';
import { GuidedSignInCard } from './GuidedSignInCard';

afterEach(cleanup);

it('keeps a pasted code that could not be sent, says why, and sends it again', async () => {
  const onSubmitCode = vi
    .fn<(code: string) => Promise<void>>()
    .mockRejectedValueOnce(new Error('The terminal has ended.'))
    .mockResolvedValueOnce();
  render(
    <GuidedSignInCard
      runtime="claude-code"
      agent="Claude Code"
      account="Claude"
      status="waiting"
      rawOutput="Open https://claude.ai/oauth/authorize?code=true"
      onSubmitCode={onSubmitCode}
    />,
  );
  const code = screen.getByRole('textbox');
  fireEvent.change(code, { target: { value: ' abc#123 ' } });
  fireEvent.click(screen.getByRole('button', { name: 'Continue' }));

  expect(await screen.findByRole('alert')).toHaveTextContent('The terminal has ended.');
  expect(code).toHaveValue(' abc#123 ');

  fireEvent.click(screen.getByRole('button', { name: 'Continue' }));
  await waitFor(() => expect(code).toHaveValue(''));
  expect(onSubmitCode).toHaveBeenCalledTimes(2);
  expect(onSubmitCode).toHaveBeenLastCalledWith('abc#123');
  expect(screen.queryByRole('alert')).toBeNull();
});
