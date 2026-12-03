// @vitest-environment jsdom
import '@testing-library/jest-dom/vitest';
import { cleanup, fireEvent, render, screen, waitFor, within } from '@testing-library/react';
import { afterEach, beforeEach, expect, it, vi } from 'vitest';
import * as api from '@/lib/api/skills';
import { getAgentConfig } from '@/lib/api/agents';
import { SkillsSection } from './SkillsSection';
import { SkillSelectionDialog } from './SkillPicker';
import { SkillImportDialog } from './SkillImportDialog';
import { agentConfig } from '@/test/connectionConfig';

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
beforeEach(() => {
  vi.mocked(getAgentConfig).mockResolvedValue(
    agentConfig({
      repos: [],
      runtimes: [],
      github_connected: false,
      github_install_url: null,
    }),
  );
  vi.mocked(api.listSkills).mockResolvedValue([skill]);
  vi.mocked(api.getSkill).mockResolvedValue(skill);
});

it('advertises and checks the current server skill size in the editor', async () => {
  vi.mocked(getAgentConfig).mockResolvedValue(
    agentConfig({
      repos: [],
      runtimes: [],
      github_connected: false,
      github_install_url: null,
      skill_limits: { ...agentConfig().skill_limits, max_skill_bytes: 8 },
    }),
  );
  render(<SkillsSection />);
  await screen.findByRole('button', { name: 'Manage Code review' });
  fireEvent.click(screen.getByRole('button', { name: 'Create skill' }));
  const dialog = within(screen.getByRole('dialog', { name: 'Create skill' }));
  await dialog.findByText('Markdown supported · up to 8 B.');
  fireEvent.change(dialog.getByLabelText('Name'), { target: { value: 'Review' } });
  fireEvent.change(dialog.getByLabelText(/^Description/), { target: { value: 'Review' } });
  fireEvent.change(dialog.getByLabelText(/^Instructions/), { target: { value: '字字字' } });
  fireEvent.click(dialog.getByRole('button', { name: 'Create skill' }));
  expect(await dialog.findByRole('alert')).toHaveTextContent('no larger than 8 B');
  expect(api.createSkill).not.toHaveBeenCalled();
});

it('checks the current server upload limit before reading a skill document', async () => {
  vi.mocked(getAgentConfig).mockResolvedValue(
    agentConfig({
      repos: [],
      runtimes: [],
      github_connected: false,
      github_install_url: null,
      skill_limits: { ...agentConfig().skill_limits, max_skill_bytes: 4 },
    }),
  );
  render(<SkillImportDialog onClose={vi.fn()} onSaved={vi.fn()} />);
  fireEvent.click(screen.getByRole('button', { name: 'Upload SKILL.md' }));
  await screen.findByText(/Up to 4 B/);
  const file = new File(['hello'], 'SKILL.md', { type: 'text/markdown' });
  const read = vi.fn().mockResolvedValue('hello');
  Object.defineProperty(file, 'text', { value: read });
  Object.defineProperty(file, 'arrayBuffer', { value: read });
  fireEvent.change(screen.getByLabelText(/^Skill file/), { target: { files: [file] } });
  fireEvent.click(screen.getByRole('button', { name: 'Preview skill' }));
  expect(await screen.findByRole('alert')).toHaveTextContent('no larger than 4 B');
  expect(read).not.toHaveBeenCalled();
  expect(api.previewSkillImport).not.toHaveBeenCalled();
});
it('bounds an upload by the largest skill the API takes while the limits are unknown', async () => {
  // /config has not answered (or could not): the file was read whole and sent,
  // and the API refused it with a pattern instead of this reason.
  vi.mocked(getAgentConfig).mockReturnValue(new Promise(() => {}));
  render(<SkillImportDialog onClose={vi.fn()} onSaved={vi.fn()} />);
  fireEvent.click(screen.getByRole('button', { name: 'Upload SKILL.md' }));
  const file = new File([new Uint8Array(64 * 1024 + 1)], 'SKILL.md', { type: 'text/markdown' });
  const read = vi.fn().mockResolvedValue(new ArrayBuffer(0));
  Object.defineProperty(file, 'arrayBuffer', { value: read });
  fireEvent.change(screen.getByLabelText(/^Skill file/), { target: { files: [file] } });
  fireEvent.click(screen.getByRole('button', { name: 'Preview skill' }));
  expect(await screen.findByRole('alert')).toHaveTextContent(
    'SKILL.md must be no larger than 64 KB.',
  );
  expect(read).not.toHaveBeenCalled();
  expect(api.previewSkillImport).not.toHaveBeenCalled();
});
/** Choose a SKILL.md of exactly these bytes, and ask for its preview. */
async function previewUpload(bytes: number[]) {
  render(<SkillImportDialog onClose={vi.fn()} onSaved={vi.fn()} />);
  fireEvent.click(screen.getByRole('button', { name: 'Upload SKILL.md' }));
  const file = new File([new Uint8Array(bytes)], 'SKILL.md', { type: 'text/markdown' });
  fireEvent.change(await screen.findByLabelText(/^Skill file/), { target: { files: [file] } });
  fireEvent.click(screen.getByRole('button', { name: 'Preview skill' }));
}
const utf8 = (text: string) => new TextEncoder().encode(text);
it.each([
  // A PNG's header: 0x89 is no UTF-8, and NUL bytes are among the rest.
  ['a binary file', [0x89, 0x50, 0x4e, 0x47, 0x0d, 0x0a, 0x1a, 0x0a, 0, 0, 0, 0x0d, 0x49, 0x48]],
  // "café" in Windows-1252, which `file.text()` read as "caf\uFFFD" and sent.
  ['a file in another encoding', [0x63, 0x61, 0x66, 0xe9]],
  // UTF-8 allows NUL; the API's body check does not.
  ['UTF-8 with NUL in it', [...utf8('---\nname: Review\n---\n'), 0]],
])('says %s is not a SKILL.md before sending it', async (_kind, bytes) => {
  await previewUpload(bytes);
  expect(await screen.findByRole('alert')).toHaveTextContent(
    'SKILL.md must be UTF-8 text without NUL characters.',
  );
  expect(api.previewSkillImport).not.toHaveBeenCalled();
});
it('says why a SKILL.md could not be read when the reason is not its encoding', async () => {
  // Only a TypeError is the decoder refusing the bytes; anything else (a string
  // too long for the engine, say) was reported as a file that is not UTF-8.
  const decode = vi.spyOn(TextDecoder.prototype, 'decode').mockImplementation(() => {
    throw new RangeError('Invalid string length');
  });
  try {
    await previewUpload([...utf8('---\nname: Review\n---\n')]);
    expect(await screen.findByRole('alert')).toHaveTextContent('Invalid string length');
    expect(screen.queryByText(/must be UTF-8 text/)).not.toBeInTheDocument();
    expect(api.previewSkillImport).not.toHaveBeenCalled();
  } finally {
    decode.mockRestore();
  }
});
it.each([
  ['with a byte order mark', [0xef, 0xbb, 0xbf], '---\nname: Review\n---\nRead the diff.'],
  ['in Chinese', [], '---\nname: 代码审查\n---\n阅读差异。'],
  ['with emoji', [], '---\nname: Review 🔍\n---\nRead the diff. ✅'],
])('sends a UTF-8 SKILL.md %s as its text', async (_kind, mark, text) => {
  vi.mocked(api.previewSkillImport).mockResolvedValue({
    ...skill,
    source: 'uploaded',
    content_digest: null,
  });
  await previewUpload([...mark, ...utf8(text)]);
  await screen.findByRole('dialog', { name: 'Review skill' });
  // The byte order mark is dropped, as `file.text()` dropped it.
  expect(api.previewSkillImport).toHaveBeenCalledWith({ content: text });
});
afterEach(() => {
  cleanup();
  vi.resetAllMocks();
});

it('creates a skill from the empty state and saves its default', async () => {
  vi.mocked(api.listSkills).mockResolvedValue([]);
  vi.mocked(api.createSkill).mockResolvedValue({ ...skill, default_enabled: true });
  render(<SkillsSection />);
  await screen.findByText('Your workflows, ready to reuse');
  fireEvent.click(screen.getByRole('button', { name: 'Create skill' }));
  const dialog = within(screen.getByRole('dialog', { name: 'Create skill' }));
  fireEvent.change(dialog.getByLabelText('Name'), { target: { value: skill.name } });
  fireEvent.change(dialog.getByLabelText(/^Description/), { target: { value: skill.description } });
  fireEvent.change(dialog.getByLabelText(/^Instructions/), {
    target: { value: skill.instructions },
  });
  fireEvent.click(dialog.getByRole('checkbox', { name: /Use by default/ }));
  fireEvent.click(dialog.getByRole('button', { name: 'Create skill' }));
  expect(await screen.findByRole('switch', { name: /Code review/ })).toBeChecked();
  expect(api.createSkill).toHaveBeenCalledWith({
    name: skill.name,
    description: skill.description,
    instructions: skill.instructions,
    default_enabled: true,
    source: 'created',
  });
});

it('uses revision fencing and refreshes a conflicting default without claiming success', async () => {
  vi.mocked(api.updateSkill).mockRejectedValue(
    new Error('This skill changed. Refresh it before saving.'),
  );
  render(<SkillsSection />);
  fireEvent.click(await screen.findByRole('switch'));
  expect(await screen.findByRole('alert')).toHaveTextContent('This skill changed');
  await waitFor(() => expect(api.listSkills).toHaveBeenCalledTimes(2));
  expect(api.updateSkill).toHaveBeenCalledWith(1, { revision: 1, default_enabled: true });
  expect(screen.getByRole('switch')).not.toBeChecked();
  expect(screen.queryByText('Defaults updated for new chats.')).not.toBeInTheDocument();
});

it('requires explicit removal and sends the inspected revision', async () => {
  vi.mocked(api.deleteSkill).mockResolvedValue(undefined);
  render(<SkillsSection />);
  fireEvent.click(await screen.findByRole('button', { name: 'Manage Code review' }));
  fireEvent.click(screen.getByRole('menuitem', { name: 'Remove skill' }));
  expect(api.deleteSkill).not.toHaveBeenCalled();
  fireEvent.click(await screen.findByRole('button', { name: 'Confirm removal' }));
  await screen.findByText('Your workflows, ready to reuse');
  expect(api.deleteSkill).toHaveBeenCalledWith(1, 1);
});

it('opens the current instructions for editing from the menu', async () => {
  render(<SkillsSection />);
  fireEvent.click(await screen.findByRole('button', { name: 'Manage Code review' }));
  fireEvent.click(screen.getByRole('menuitem', { name: 'Edit skill' }));
  expect(await screen.findByLabelText(/^Instructions/)).toHaveValue(skill.instructions);
  expect(api.getSkill).toHaveBeenCalledWith(skill.id);
  expect(screen.queryByRole('menu')).not.toBeInTheDocument();
});

it('supports keyboard menu navigation, dismissal, and returning focus', async () => {
  render(<SkillsSection />);
  const trigger = await screen.findByRole('button', { name: 'Manage Code review' });
  fireEvent.click(trigger);
  expect(screen.getByRole('menuitem', { name: 'View details' })).toHaveFocus();
  fireEvent.keyDown(document.activeElement!, { key: 'ArrowDown' });
  expect(screen.getByRole('menuitem', { name: 'Edit skill' })).toHaveFocus();
  fireEvent.keyDown(document.activeElement!, { key: 'End' });
  expect(screen.getByRole('menuitem', { name: 'Remove skill' })).toHaveFocus();
  fireEvent.keyDown(document.activeElement!, { key: 'Escape' });
  expect(screen.queryByRole('menu')).not.toBeInTheDocument();
  expect(trigger).toHaveFocus();
  fireEvent.click(trigger);
  fireEvent.pointerDown(document.body);
  expect(screen.queryByRole('menu')).not.toBeInTheDocument();
});

it('shows when a skill was added and keeps its complete description in details', async () => {
  const added = new Date();
  added.setDate(added.getDate() - 3);
  vi.mocked(api.listSkills).mockResolvedValue([
    { ...skill, created_at: added.toISOString(), updated_at: new Date().toISOString() },
  ]);
  render(<SkillsSection />);
  expect((await screen.findAllByText('Added 3 days ago'))[0]).toBeInTheDocument();
  fireEvent.click(screen.getByRole('button', { name: 'View Code review' }));
  expect(within(screen.getByRole('dialog')).getByText(skill.description)).toBeInTheDocument();
  expect(await screen.findByText(skill.instructions)).toBeInTheDocument();
});

it('shows only names and switches in the conversation picker without changing account defaults', async () => {
  const applied = vi.fn();
  render(<SkillSelectionDialog selected={[]} onApply={applied} onClose={vi.fn()} />);
  const toggle = await screen.findByRole('switch', { name: skill.name });
  expect(toggle).not.toBeChecked();
  expect(screen.queryByText(skill.description)).not.toBeInTheDocument();
  expect(screen.queryByText(/KB selected/)).not.toBeInTheDocument();
  fireEvent.click(toggle);
  expect(toggle).toBeChecked();
  expect(applied).not.toHaveBeenCalled();
  fireEvent.click(screen.getByRole('button', { name: 'Apply' }));
  expect(applied).toHaveBeenCalledWith([skill]);
  expect(api.updateSkill).not.toHaveBeenCalled();
});

it('previews GitHub content before writing and confirms the reviewed digest', async () => {
  const preview: api.SkillImportPreviewApi = {
    name: skill.name,
    description: skill.description,
    instructions: skill.instructions,
    source: 'github',
    source_url: 'https://github.com/example/skills',
    source_revision: 'a'.repeat(40),
    content_digest: 'b'.repeat(64),
  };
  vi.mocked(api.previewSkillImport).mockResolvedValue(preview);
  vi.mocked(api.importGitHubSkill).mockResolvedValue(skill);
  const saved = vi.fn();
  render(<SkillImportDialog onClose={vi.fn()} onSaved={saved} />);
  fireEvent.change(screen.getByLabelText(/^GitHub URL/), { target: { value: preview.source_url } });
  fireEvent.click(screen.getByRole('button', { name: 'Preview skill' }));
  await screen.findByRole('dialog', { name: 'Review skill' });
  expect(api.importGitHubSkill).not.toHaveBeenCalled();
  expect(api.createSkill).not.toHaveBeenCalled();
  expect(screen.getByText(/Referenced files and scripts are not included/)).toBeInTheDocument();
  fireEvent.click(screen.getByRole('button', { name: 'Import skill' }));
  await waitFor(() => expect(saved).toHaveBeenCalledWith(skill));
  expect(api.importGitHubSkill).toHaveBeenCalledWith({
    url: preview.source_url,
    name: skill.name,
    content_digest: preview.content_digest,
    default_enabled: false,
  });
});

it('previews uploaded SKILL.md and saves the reviewed instructions only after confirmation', async () => {
  const markdown =
    '---\nname: Code review\ndescription: Review a pull request\n---\nRead the diff.';
  const file = new File([markdown], 'SKILL.md', { type: 'text/markdown' });
  vi.mocked(api.previewSkillImport).mockResolvedValue({
    ...skill,
    source: 'uploaded',
    content_digest: null,
  });
  vi.mocked(api.createSkill).mockResolvedValue(skill);
  const saved = vi.fn();
  render(<SkillImportDialog onClose={vi.fn()} onSaved={saved} />);
  fireEvent.click(screen.getByRole('button', { name: 'Upload SKILL.md' }));
  fireEvent.change(screen.getByLabelText(/^Skill file/), { target: { files: [file] } });
  fireEvent.click(screen.getByRole('button', { name: 'Preview skill' }));
  await screen.findByRole('dialog', { name: 'Review skill' });
  expect(api.previewSkillImport).toHaveBeenCalledWith({ content: markdown });
  expect(api.createSkill).not.toHaveBeenCalled();
  fireEvent.click(screen.getByRole('button', { name: 'Import skill' }));
  await waitFor(() => expect(saved).toHaveBeenCalledWith(skill));
  expect(api.createSkill).toHaveBeenCalledWith(
    expect.objectContaining({ source: 'uploaded', instructions: skill.instructions }),
  );
});

it('keeps the current selection on cancel and applies an explicit empty selection', async () => {
  const applied = vi.fn();
  const closed = vi.fn();
  const view = render(
    <SkillSelectionDialog selected={[skill]} onApply={applied} onClose={closed} />,
  );
  fireEvent.click(await screen.findByRole('switch'));
  fireEvent.click(screen.getByRole('button', { name: 'Cancel' }));
  expect(closed).toHaveBeenCalledOnce();
  expect(applied).not.toHaveBeenCalled();
  view.unmount();
  render(<SkillSelectionDialog selected={[skill]} onApply={applied} onClose={closed} />);
  expect(await screen.findByRole('switch')).toBeChecked();
  fireEvent.click(screen.getByRole('switch'));
  fireEvent.click(screen.getByRole('button', { name: 'Apply' }));
  expect(applied).toHaveBeenCalledWith([]);
});

it('requires deselecting a removed saved skill before applying changes', async () => {
  vi.mocked(api.listSkills).mockResolvedValue([]);
  const applied = vi.fn();
  render(<SkillSelectionDialog selected={[skill]} onApply={applied} onClose={vi.fn()} />);
  await screen.findByText(/Removed from library/);
  expect(screen.getByRole('button', { name: 'Apply' })).toBeDisabled();
  fireEvent.click(screen.getByRole('switch'));
  fireEvent.click(screen.getByRole('button', { name: 'Apply' }));
  expect(applied).toHaveBeenCalledWith([]);
});

it('closes on Escape without letting the conversation shortcut handle it', async () => {
  const outside = vi.fn();
  const closed = vi.fn();
  render(
    <div onKeyDown={outside}>
      <SkillSelectionDialog selected={[]} onApply={vi.fn()} onClose={closed} />
    </div>,
  );
  await screen.findByRole('switch');
  fireEvent.keyDown(screen.getByRole('button', { name: 'Apply' }), { key: 'Escape' });
  expect(closed).toHaveBeenCalledOnce();
  expect(outside).not.toHaveBeenCalled();
});

it('blocks oversized combinations and allows a selection at the limit', async () => {
  const changed = vi.fn();
  vi.mocked(api.listSkills).mockResolvedValue([
    { ...skill, instruction_bytes: 64 * 1024 },
    { ...skill, id: 2, name: 'Large two', instruction_bytes: 64 * 1024 },
    { ...skill, id: 3, name: 'Large three', instruction_bytes: 1 },
  ]);
  render(
    <SkillSelectionDialog
      limits={agentConfig().skill_limits}
      selected={[]}
      onApply={changed}
      onClose={vi.fn()}
    />,
  );
  const checkboxes = await screen.findAllByRole('switch');
  for (const checkbox of checkboxes) fireEvent.click(checkbox);
  expect(screen.getByRole('button', { name: 'Apply' })).toBeDisabled();
  expect(screen.getByRole('alert')).toHaveTextContent('Unselect a skill');
  fireEvent.click(checkboxes[2]);
  expect(screen.queryByRole('alert')).not.toBeInTheDocument();
  expect(screen.getByRole('button', { name: 'Apply' })).toBeEnabled();
  fireEvent.click(screen.getByRole('button', { name: 'Apply' }));
  expect(changed).toHaveBeenCalledWith([
    expect.objectContaining({ id: 1 }),
    expect.objectContaining({ id: 2 }),
  ]);
});
