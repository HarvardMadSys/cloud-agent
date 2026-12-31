import { describe, expect, it } from 'vitest';
import type { AgentThreadMessageApi } from '@/lib/api/agents';
import { mapThreadMessage } from './threadMessage';

const message = (role: 'user' | 'assistant', content: string) =>
  ({ id: 'm1', role, content, job_id: 'j1' }) as AgentThreadMessageApi;

describe('mapThreadMessage', () => {
  it('leaves the runtime notices out of a stored reply', () => {
    expect(
      mapThreadMessage(message('assistant', 'Done.\n\n<system-reminder>x</system-reminder>'))
        .content,
    ).toBe('Done.');
  });

  it('keeps what the owner wrote as it is', () => {
    const text = 'Why does <system-reminder>x</system-reminder> show?';
    expect(mapThreadMessage(message('user', text)).content).toBe(text);
  });
});
