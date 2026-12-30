// @vitest-environment jsdom
import '@testing-library/jest-dom/vitest';
import { cleanup, fireEvent, render, screen, waitFor } from '@testing-library/react';
import { afterEach, beforeEach, describe, expect, it, vi } from 'vitest';
import type { SkillApi } from '@/lib/api/skills';
import { getAgentConfig } from '@/lib/api/agents';
import { agentConfig } from '@/test/connectionConfig';
import { pressOutsideDialog } from '@/test/dialogs';
import { SkillEditor } from './SkillEditor';

vi.mock('@/lib/api/skills', () => ({ createSkill: vi.fn(), updateSkill: vi.fn() }));
vi.mock('@/lib/api/agents', () => ({ getAgentConfig: vi.fn() }));

const skill: SkillApi = {
  id: 1,
  name: 'Code review',
  description: 'Review a pull request',
  instructions: 'Read the diff.',
  source: 'created',
  source_url: null,
  source_revision: null,
  revision: 1,
  default_enabled: false,
  content_revision: 1,
  instruction_bytes: 14,
  created_at: '2026-09-17T00:00:00Z',
  updated_at: '2026-09-17T00:00:00Z',
};

beforeEach(() => void vi.mocked(getAgentConfig).mockResolvedValue(agentConfig()));
afterEach(cleanup);

async function open(edited?: SkillApi) {
  const onClose = vi.fn();
  render(<SkillEditor skill={edited} onClose={onClose} onSaved={vi.fn()} />);
  await screen.findByText(/Markdown supported · up to/);
  return onClose;
}
const press = (name: string) => fireEvent.click(screen.getByRole('button', { name }));
const instructions = () => screen.getByLabelText(/^Instructions/);
const question = () => screen.queryByRole('dialog', { name: 'Discard unsaved changes?' });

const WAYS_OUT: [string, () => void][] = [
  ['Escape', () => fireEvent.keyDown(document.activeElement!, { key: 'Escape' })],
  ['the X', () => press('Close skill dialog')],
  ['a press outside', pressOutsideDialog],
  ['Cancel', () => press('Cancel')],
];

describe.each(WAYS_OUT)('leaving the skill editor by %s', (_way, leave) => {
  it.each([
    ['a new skill', undefined],
    ['a saved skill', skill],
  ])('asks before it drops what was typed in %s', async (_which, edited) => {
    const onClose = await open(edited);
    fireEvent.change(instructions(), { target: { value: 'Run the tests.' } });
    leave();
    expect(question()).toBeVisible();
    press('Keep editing');
    await waitFor(() => expect(question()).not.toBeInTheDocument());
    expect(instructions()).toHaveValue('Run the tests.');
    expect(onClose).not.toHaveBeenCalled();
    leave();
    press('Discard');
    await waitFor(() => expect(onClose).toHaveBeenCalledOnce());
  });

  it('closes at once while nothing differs from what was opened', async () => {
    const onClose = await open(skill);
    fireEvent.change(instructions(), { target: { value: 'Run the tests.' } });
    fireEvent.change(instructions(), { target: { value: skill.instructions } });
    leave();
    expect(question()).not.toBeInTheDocument();
    expect(onClose).toHaveBeenCalledOnce();
  });
});
