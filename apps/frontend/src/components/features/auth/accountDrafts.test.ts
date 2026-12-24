// @vitest-environment jsdom
import { expect, it } from 'vitest';

import { composerDraftStorageKey } from '@/components/features/agents/composer/useComposerDraft';
import { sideChatKeys } from '@/components/features/agents/conversation/sideChatStorage';
import { rememberReturn } from '@/components/features/agents/githubReturn';
import { clearAccountDrafts } from './accountDrafts';

it('leaves nothing an account typed in the browser', () => {
  localStorage.setItem(composerDraftStorageKey('alice', 'thread'), 'secret follow-up');
  sessionStorage.setItem(sideChatKeys('alice', 'thread', 'side').draft, 'secret question');
  const draft = {
    task: 'secret task',
    repo: 'example-org/example-repo',
    runtime: 'codex',
    chosenModel: '',
    chosenModelConnectionId: '',
  };
  rememberReturn('/', draft, 'alice');
  rememberReturn('/', draft);
  expect(JSON.stringify({ ...localStorage, ...sessionStorage })).toContain('secret task');

  clearAccountDrafts('alice');

  expect(JSON.stringify({ ...localStorage, ...sessionStorage })).not.toContain('secret');
});
