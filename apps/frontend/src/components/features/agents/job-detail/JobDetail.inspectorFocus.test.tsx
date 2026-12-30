// @vitest-environment jsdom
import { answerQueue, did } from '@/test/jobDetailPage';
import { trajectoryLink } from '@/test/chatSteps';
import { displayJob } from '@/test/displayJob';
import { answer, call, text } from '@/test/trajectories';
import '@/test/panelsLoaded';
import '@testing-library/jest-dom/vitest';

import { cleanup, fireEvent, render, screen, waitFor, within } from '@testing-library/react';
import { afterEach, beforeAll, beforeEach, describe, expect, it } from 'vitest';

import { LocaleProvider } from '@/components/providers/LocaleProvider';
import { LOCALE_STORAGE_KEY } from '@/lib/i18n/locales';
import { loadDictionary } from '@/lib/i18n/translate';
import { transcriptPresentationDefaultKey } from '@/components/features/agents/conversation/transcriptPresentation';
import { JobDetail } from './JobDetail';

answerQueue('job-a', 'succeeded', { mid_turn_input_supported: true });

/** One assistant message and the call it made: the turn's steps 2 and 3. */
const PAGE = did(
  displayJob({ id: 'job-a', threadId: 'thread-a', title: 'Task thread-a' }),
  answer(1, [text('Running the tests.'), call('Bash', { command: 'pytest -q' }, '2 passed')]),
);

beforeAll(async () => {
  await loadDictionary('zh-CN');
});

beforeEach(() => {
  localStorage.setItem(LOCALE_STORAGE_KEY, 'zh-CN');
});

afterEach(() => {
  cleanup();
  localStorage.clear();
});

async function openCallDetails() {
  render(
    <LocaleProvider>
      <JobDetail {...PAGE} />
    </LocaleProvider>,
  );
  fireEvent.click(await screen.findByRole('button', { name: '轨迹' }));
  fireEvent.click(await screen.findByText('Bash'));
  const inspector = document.getElementById('job-inspector-pane')!;
  const close = await within(inspector).findByRole('button', { name: '关闭详情' });
  await waitFor(() => expect(close).toHaveFocus());
  return { inspector, close };
}

describe('the step details in Chinese', () => {
  it('take focus when the reader picks another step in the list', async () => {
    const { inspector, close } = await openCallDetails();
    const message = within(screen.getByRole('region', { name: '轨迹' })).getByRole('button', {
      name: /Running the tests/,
    });
    message.focus();
    fireEvent.click(message);

    expect(inspector).toHaveTextContent('Running the tests.');
    expect(close).toHaveFocus();
  });

  it('take focus when the link the reader followed inside them goes away', async () => {
    const { inspector, close } = await openCallDetails();
    const link = within(inspector).getByRole('button', { name: '助手消息 ›' });
    link.focus();
    fireEvent.click(link);

    expect(link).not.toBeInTheDocument();
    expect(inspector).toHaveTextContent('Running the tests.');
    expect(close).toHaveFocus();
  });

  it('keep focus when the reader clears the search that hid their step', async () => {
    const { inspector, close } = await openCallDetails();
    // Only the message says "Running", so the search hides the Bash call.
    fireEvent.change(screen.getByRole('searchbox', { name: '搜索步骤' }), {
      target: { value: 'Running' },
    });
    const clear = within(inspector).getByRole('button', { name: '清除搜索' });
    clear.focus();
    fireEvent.click(clear);

    expect(clear).not.toBeInTheDocument();
    expect(screen.getByRole('searchbox', { name: '搜索步骤' })).toHaveValue('');
    expect(close).toHaveFocus();
  });
});

describe('a step in Chat', () => {
  it('opens the call’s own step, not the message that made it', async () => {
    // Compact folds a finished run's calls.
    localStorage.setItem(transcriptPresentationDefaultKey('reader'), 'standard');
    render(
      <LocaleProvider>
        <JobDetail {...PAGE} userId="reader" />
      </LocaleProvider>,
    );
    await screen.findByRole('button', { name: /pytest -q/ });
    fireEvent.click(trajectoryLink('运行 pytest -q'));

    const inspector = document.getElementById('job-inspector-pane')!;
    expect(
      await within(inspector).findByRole('button', { name: '助手消息 ›' }),
    ).toBeInTheDocument();
    expect(inspector).not.toHaveTextContent('Running the tests.');
  });
});
