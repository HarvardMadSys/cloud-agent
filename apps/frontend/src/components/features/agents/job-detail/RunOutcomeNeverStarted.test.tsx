// @vitest-environment jsdom
import '@testing-library/jest-dom/vitest';

import { cleanup, render, screen } from '@testing-library/react';
import { afterEach, beforeAll, describe, expect, it, vi } from 'vitest';

import { LocaleProvider } from '@/components/providers/LocaleProvider';
import type { AgentJobApi } from '@/lib/api/agents';
import { LOCALE_STORAGE_KEY } from '@/lib/i18n/locales';
import { loadDictionary, translate } from '@/lib/i18n/translate';
import { RUNNING_JOB } from '@/test/agentJobs';

import { toDisplayJob } from '../adapt/jobAdapter';
import { runtimeNote } from './JobComposer';
import { OutcomeCard } from './RunOutcome';

// A chat stopped while its first turn was still queued never had a sandbox: no
// host took the turn, so nothing ran and nothing was saved. Its card and its
// composer say so, and it offers no download of a workspace that does not
// exist. Once the chat has had a sandbox, a stopped turn keeps both.

const STOPPED_BEFORE = 'It was stopped before it started, so nothing changed.';
const SAVED_CHANGES = 'Send a follow-up to continue from any saved intermediate changes.';

/** A turn stopped while queued, as the API sends it: no sandbox, no changes. */
function stopped(overrides: Partial<AgentJobApi> = {}) {
  return toDisplayJob(
    { ...RUNNING_JOB, repo: null, state: 'cancelled', conversation_state: 'idle', ...overrides },
    {},
  );
}

function card(job: ReturnType<typeof stopped>) {
  render(<OutcomeCard job={job} onOpenDiff={vi.fn()} />);
}

const english = (key: Parameters<typeof translate>[1], vars?: Parameters<typeof translate>[2]) =>
  translate('en', key, vars);

beforeAll(async () => {
  // Chinese loads on demand, and one test reads it synchronously.
  await loadDictionary('zh-CN');
});
afterEach(() => {
  cleanup();
  localStorage.clear();
});

describe('a chat stopped before it had a sandbox', () => {
  it('offers no download of a temporary workspace, and no saved changes', () => {
    card(stopped());
    expect(screen.getByText('Run stopped')).toBeInTheDocument();
    expect(screen.getByText(new RegExp(`^${STOPPED_BEFORE}`))).toBeInTheDocument();
    expect(screen.queryByText(SAVED_CHANGES)).not.toBeInTheDocument();
    expect(screen.queryByRole('button', { name: 'Download workspace' })).not.toBeInTheDocument();
  });

  it('says a repository chat changed nothing either', () => {
    card(stopped({ repo: 'o/n' }));
    expect(screen.getByText(new RegExp(`^${STOPPED_BEFORE}`))).toBeInTheDocument();
    expect(screen.queryByText(SAVED_CHANGES)).not.toBeInTheDocument();
  });

  it('says so in Chinese', async () => {
    localStorage.setItem(LOCALE_STORAGE_KEY, 'zh-CN');
    render(
      <LocaleProvider>
        <OutcomeCard job={stopped()} onOpenDiff={vi.fn()} />
      </LocaleProvider>,
    );
    expect(
      await screen.findByText('运行在开始前就已停止，没有做任何更改。发送后续消息即可重试。'),
    ).toBeInTheDocument();
  });

  it('promises the next message nothing to restore', () => {
    expect(runtimeNote(stopped(), false, english)).toBe('Inherits claude-code');
  });
});

describe('a chat stopped after it had a sandbox', () => {
  const ran = { sandbox_id: 'asbx_1' };

  it('keeps the download and the saved changes', () => {
    card(stopped(ran));
    expect(screen.getByText(SAVED_CHANGES)).toBeInTheDocument();
    expect(screen.getByRole('button', { name: 'Download workspace' })).toBeInTheDocument();
  });

  it('restores them with the next message', () => {
    expect(runtimeNote(stopped(ran), false, english)).toBe(
      'Restores any saved changes · claude-code',
    );
  });
});
