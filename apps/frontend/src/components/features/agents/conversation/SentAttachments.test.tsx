// @vitest-environment jsdom
import '@testing-library/jest-dom/vitest';

import { cleanup, render, screen, within } from '@testing-library/react';
import { afterEach, describe, expect, it } from 'vitest';

import { HistoryTurn } from './ChatMessages';
import { UserMessage } from './MessageBubbles';
import { filesSentWith, sentChips } from './SentAttachments';
import type { AttachedFile, AgentThreadMessage } from '../types';
import type { ConversationTurnDescription } from './conversationTurnNavigation';

// A sent prompt names the files it carried, so a reader can tell the agent
// had them: one chip per file, one per uploaded folder.

const FILES: AttachedFile[] = [
  { path: 'style_guide.md', sizeBytes: 2048 },
  { path: 'specs/api.md', sizeBytes: 100 },
  { path: 'specs/db.md', sizeBytes: 300 },
];

afterEach(cleanup);

describe('the files a sent prompt carried', () => {
  it('makes one chip per file and one per uploaded folder, in the order they were sent', () => {
    expect(sentChips(FILES)).toEqual([
      {
        key: 'style_guide.md',
        label: 'style_guide.md',
        path: 'style_guide.md',
        bytes: 2048,
        files: 1,
        folder: false,
      },
      { key: 'dir:specs/', label: 'specs/', path: 'specs/', bytes: 400, files: 2, folder: true },
    ]);
    expect(sentChips([])).toEqual([]);
  });

  it('names each one over the bubble, with its size and where the agent read it', () => {
    render(<UserMessage text="Follow the style guide." attachments={FILES} />);
    const list = screen.getByRole('list', { name: 'Attached files' });
    const chips = within(list).getAllByRole('listitem');
    expect(chips).toHaveLength(2);
    expect(chips[0]).toHaveTextContent('style_guide.md');
    expect(chips[0]).toHaveTextContent('2 KB');
    expect(chips[0]).toHaveAttribute('title', 'In the sandbox at /uploads/style_guide.md');
    expect(chips[1]).toHaveTextContent('specs/');
    expect(chips[1]).toHaveTextContent('2 files');
    expect(chips[1]).toHaveAttribute('title', 'In the sandbox at /uploads/specs/');
    // The workspace browser cannot open /uploads, so a chip is not a control.
    expect(within(list).queryByRole('button')).not.toBeInTheDocument();
    // The chips come before the text they went with.
    expect(
      list.compareDocumentPosition(screen.getByText('Follow the style guide.')) &
        Node.DOCUMENT_POSITION_FOLLOWING,
    ).toBeTruthy();
  });

  it('counts a folder of one file as one file', () => {
    render(
      <UserMessage text="See the notes." attachments={[{ path: 'notes/a.md', sizeBytes: 10 }]} />,
    );
    const chip = within(screen.getByRole('list', { name: 'Attached files' })).getByRole('listitem');
    expect(chip).toHaveTextContent('notes/');
    expect(chip).toHaveTextContent('1 file');
    expect(chip).not.toHaveTextContent('1 files');
  });

  it('shows nothing for a prompt without files', () => {
    render(<UserMessage text="No files." />);
    expect(screen.queryByRole('list', { name: 'Attached files' })).not.toBeInTheDocument();
  });

  it('goes with a stored turn’s first prompt message, once', () => {
    const prompt: AgentThreadMessage = {
      id: 1,
      role: 'user',
      content: 'Follow the style guide.',
      jobId: 'turn',
      createdAt: null,
    };
    const later: AgentThreadMessage = { ...prompt, id: 2, content: 'Use tabs.' };
    // Only the first of the turn's prompt messages carries the files.
    const turn: ConversationTurnDescription = {
      key: 'turn',
      jobId: 'turn',
      displayNo: 1,
      state: 'done',
      messages: [prompt, later],
      events: [],
      fallbackResponses: [],
      promptCard: null,
      attachments: FILES.slice(0, 1),
      forkable: false,
      toolCalls: 0,
      prompt: prompt.content,
      lastResponse: '',
      isCurrent: false,
    };
    render(<HistoryTurn turn={turn} busy={false} />);
    const lists = screen.getAllByRole('list', { name: 'Attached files' });
    expect(lists).toHaveLength(1);
    const bubble = screen.getByText('Follow the style guide.').closest('[data-block-key]')!;
    expect(bubble).toContainElement(lists[0]);
    // A turn whose prompt is its own card carries them there.
    cleanup();
    render(
      <HistoryTurn
        turn={{ ...turn, messages: [], promptCard: 'Follow the style guide.' }}
        busy={false}
      />,
    );
    expect(
      within(screen.getByText('Follow the style guide.').closest('[data-block-key]')!).getByRole(
        'list',
        { name: 'Attached files' },
      ),
    ).toHaveTextContent('style_guide.md');
  });

  it('goes with the prompt, not a message sent into the turn or a reply', () => {
    const message = (id: number, fields: Partial<AgentThreadMessage>): AgentThreadMessage => ({
      id,
      role: 'user',
      content: `Message ${id}`,
      jobId: 'turn',
      createdAt: null,
      ...fields,
    });
    // The transcript of the turn a run is writing: a reply, a steer, then the prompt.
    const reply = message(1, { role: 'assistant' });
    const steer = message(2, { midTurn: true });
    const prompt = message(3, {});
    const turn = { messages: [reply, steer, prompt], promptCard: null, attachments: FILES };
    expect([reply, steer, prompt].map((item) => filesSentWith(turn, item))).toEqual([
      undefined,
      undefined,
      FILES,
    ]);
    // A separate prompt card carries them, and a turn without files has none.
    expect(filesSentWith({ ...turn, promptCard: 'Message 3' }, prompt)).toBeUndefined();
    expect(filesSentWith({ ...turn, attachments: undefined }, prompt)).toBeUndefined();
  });
});
