// @vitest-environment jsdom
import '@testing-library/jest-dom/vitest';
import { act, cleanup, fireEvent, render, screen, within } from '@testing-library/react';
import { afterEach, beforeEach, describe, expect, it, vi } from 'vitest';
import * as api from '@/lib/api/skills';
import { getAgentConfig } from '@/lib/api/agents';
import { APIError } from '@/lib/utils/errors';
import { agentConfig } from '@/test/connectionConfig';
import { SkillsSection } from './SkillsSection';

// The control pressed keeps focus while its change is saved and after: it is
// marked aria-disabled meanwhile, not disabled, and a second press does nothing.

vi.mock('@/lib/api/skills', () => ({
  listSkills: vi.fn(),
  getSkill: vi.fn(),
  createSkill: vi.fn(),
  updateSkill: vi.fn(),
  deleteSkill: vi.fn(),
  previewSkillImport: vi.fn(),
  importGitHubSkill: vi.fn(),
}));
vi.mock('@/lib/api/agents', () => ({ getAgentConfig: vi.fn() }));

const skill: api.SkillApi = {
  id: 1,
  name: 'Code review',
  description: 'Review a pull request',
  instructions: 'Read the diff.',
  source: 'created',
  source_url: null,
  source_revision: null,
  revision: 1,
  default_enabled: false,
  created_at: '2026-09-17T00:00:00Z',
  updated_at: '2026-09-17T00:00:00Z',
};

/** A request the test answers when it chooses. */
function held<T>() {
  let resolve!: (value: T) => void;
  let reject!: (reason: unknown) => void;
  const promise = new Promise<T>((done, fail) => {
    resolve = done;
    reject = fail;
  });
  return { promise, resolve, reject };
}

const refusal = () => new APIError('conflict', 'This skill changed. Reload and try again.', 409);

/** Focus, press, and check what pressing it while it works does. */
function pressWhileBusy(control: HTMLElement, request: unknown) {
  control.focus();
  fireEvent.click(control);
  expect(control).toHaveAttribute('aria-disabled', 'true');
  expect(control).toBeEnabled();
  expect(control).toHaveFocus();
  fireEvent.click(control);
  expect(request).toHaveBeenCalledTimes(1);
}

beforeEach(() => {
  vi.resetAllMocks();
  vi.mocked(getAgentConfig).mockResolvedValue(
    agentConfig({ repos: [], runtimes: [], github_connected: false, github_install_url: null }),
  );
  vi.mocked(api.listSkills).mockResolvedValue([skill]);
  vi.mocked(api.getSkill).mockResolvedValue(skill);
});
afterEach(cleanup);

describe('the skill pressed keeps focus', () => {
  it('on its Auto-use switch in the library', async () => {
    const answer = held<api.SkillApi>();
    vi.mocked(api.updateSkill).mockReturnValue(answer.promise);
    render(<SkillsSection />);
    const toggle = await screen.findByRole('switch', { name: 'Auto-use Code review in new chats' });
    pressWhileBusy(toggle, api.updateSkill);
    await act(async () => answer.resolve({ ...skill, revision: 2, default_enabled: true }));
    expect(toggle).toBeChecked();
    expect(toggle).toHaveAttribute('aria-disabled', 'false');
    expect(toggle).toHaveFocus();
  });

  it('on Use by default in its details', async () => {
    const answer = held<api.SkillApi>();
    vi.mocked(api.updateSkill).mockReturnValue(answer.promise);
    render(<SkillsSection />);
    fireEvent.click(await screen.findByRole('button', { name: 'View Code review' }));
    const dialog = within(await screen.findByRole('dialog', { name: 'Code review' }));
    const choice = await dialog.findByRole('checkbox', { name: /Use by default in new chats/ });
    pressWhileBusy(choice, api.updateSkill);
    await act(async () => answer.resolve({ ...skill, revision: 2, default_enabled: true }));
    expect(choice).toBeChecked();
    expect(choice).not.toHaveAttribute('aria-disabled');
    expect(choice).toHaveFocus();
  });

  it('on Confirm removal, when the removal is refused', async () => {
    const answer = held<void>();
    vi.mocked(api.deleteSkill).mockReturnValue(answer.promise);
    render(<SkillsSection />);
    fireEvent.click(await screen.findByRole('button', { name: 'View Code review' }));
    const dialog = within(await screen.findByRole('dialog', { name: 'Code review' }));
    fireEvent.click(await dialog.findByRole('button', { name: 'Remove skill' }));
    const confirm = dialog.getByRole('button', { name: 'Confirm removal' });
    pressWhileBusy(confirm, api.deleteSkill);
    expect(confirm).toHaveTextContent('Removing…');
    await act(async () => answer.reject(refusal()));
    expect(await dialog.findByRole('alert')).toHaveTextContent('This skill changed');
    expect(confirm).toHaveTextContent('Confirm removal');
    expect(confirm).toHaveAttribute('aria-disabled', 'false');
    expect(confirm).toHaveFocus();
  });

  it('on Create skill in the editor, and in the name field Enter was pressed in', async () => {
    const answer = held<api.SkillApi>();
    vi.mocked(api.createSkill).mockReturnValue(answer.promise);
    render(<SkillsSection />);
    await screen.findByRole('switch', { name: 'Auto-use Code review in new chats' });
    fireEvent.click(screen.getByRole('button', { name: 'Create skill' }));
    const dialog = within(screen.getByRole('dialog', { name: 'Create skill' }));
    const name = dialog.getByLabelText('Name');
    fireEvent.change(name, { target: { value: 'Release notes' } });
    fireEvent.change(dialog.getByLabelText(/^Description/), { target: { value: 'Draft them' } });
    fireEvent.change(dialog.getByLabelText(/^Instructions/), {
      target: { value: 'List changes.' },
    });
    const save = dialog.getByRole('button', { name: 'Create skill' });
    pressWhileBusy(save, api.createSkill);
    await act(async () => answer.reject(refusal()));
    expect(await dialog.findByRole('alert')).toBeVisible();
    expect(save).toHaveAttribute('aria-disabled', 'false');
    expect(save).toHaveFocus();

    // Enter in the name submits the form: the field stays focused, read-only.
    const again = held<api.SkillApi>();
    vi.mocked(api.createSkill).mockReturnValue(again.promise);
    name.focus();
    fireEvent.submit(name.closest('form')!);
    expect(api.createSkill).toHaveBeenCalledTimes(2);
    expect(name).toBeEnabled();
    expect(name).toHaveAttribute('readonly');
    expect(name).toHaveFocus();
    await act(async () => again.reject(refusal()));
    expect(name).not.toHaveAttribute('readonly');
    expect(name).toHaveFocus();
  });

  it('on Preview skill in the import dialog, which then offers Import skill', async () => {
    const answer = held<api.SkillImportPreviewApi>();
    vi.mocked(api.previewSkillImport).mockReturnValue(answer.promise);
    render(<SkillsSection />);
    await screen.findByRole('switch', { name: 'Auto-use Code review in new chats' });
    fireEvent.click(screen.getByRole('button', { name: 'Import skill' }));
    const dialog = within(screen.getByRole('dialog', { name: 'Import skill' }));
    fireEvent.change(dialog.getByLabelText(/^GitHub URL/), {
      target: { value: 'https://github.com/example/skills/tree/main/review' },
    });
    const preview = dialog.getByRole('button', { name: 'Preview skill' });
    pressWhileBusy(preview, api.previewSkillImport);
    expect(preview).toHaveTextContent('Reading…');
    await act(async () =>
      answer.resolve({
        name: 'review',
        description: 'Review changes',
        instructions: 'Read the diff.',
        source: 'github',
        source_url: 'https://github.com/example/skills/tree/main/review',
        source_revision: 'abcdef0123456789',
        content_digest: 'digest',
      }),
    );
    expect(preview).toHaveTextContent('Import skill');
    expect(preview).toHaveAttribute('aria-disabled', 'false');
    expect(preview).toHaveFocus();
  });
});
