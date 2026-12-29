// @vitest-environment jsdom
import '@testing-library/jest-dom/vitest';
import { act, cleanup, fireEvent, render, screen, waitFor } from '@testing-library/react';
import { afterEach, beforeEach, expect, it, vi } from 'vitest';
import { clearAccountResources } from '@/components/features/profile/accountResource';
import { deleteSkill, getSkill, listSkills, type SkillSummaryApi } from '@/lib/api/skills';
import { deferred } from '@/test/deferred';
import { expectWaiting, press } from '@/test/heldRequest';
import { skillSummary } from '@/test/skills';
import { SkillSelectionDialog } from './SkillPicker';
import { SkillsSection } from './SkillsSection';

vi.mock('@/components/providers/AuthProvider', () => ({ useSignedInAccount: () => 'alice' }));
vi.mock('@/lib/api/skills', () => ({
  listSkills: vi.fn(),
  getSkill: vi.fn(),
  deleteSkill: vi.fn(),
}));

const review = skillSummary({ id: 1, name: 'Review' });
const deploy = skillSummary({ id: 2, name: 'Deploy' });

const picker = (selected: SkillSummaryApi[] = []) => {
  const onApply = vi.fn();
  const view = render(
    <SkillSelectionDialog selected={selected} onApply={onApply} onClose={vi.fn()} />,
  );
  return { ...view, onApply };
};
const shown = () => screen.queryAllByRole('switch').map((toggle) => toggle.title);
const apply = () => screen.getByRole('button', { name: 'Apply' });

/** A first opening, whose list is there for the next. */
async function openedOnce(skills: SkillSummaryApi[]) {
  vi.mocked(listSkills).mockResolvedValueOnce(skills);
  const first = picker();
  await waitFor(() => expect(shown()).toEqual(skills.map(({ name }) => name)));
  first.unmount();
}

beforeEach(() => void vi.mocked(listSkills).mockReset());
afterEach(() => {
  cleanup();
  clearAccountResources();
});

it('opens with the last skills, and takes in what changed elsewhere since', async () => {
  await openedOnce([review]);
  const behind = deferred<SkillSummaryApi[]>();
  vi.mocked(listSkills).mockReturnValueOnce(behind.promise);
  const { onApply } = picker();
  expect(shown()).toEqual(['Review']);
  expect(screen.queryByText('Loading skills…')).not.toBeInTheDocument();
  fireEvent.click(screen.getByRole('switch', { name: 'Review' }));

  // Another tab removed the one just switched on, and added one.
  await act(async () => behind.resolve([deploy]));
  expect(shown()).toEqual(['Deploy']);
  fireEvent.click(screen.getByRole('switch', { name: 'Deploy' }));
  fireEvent.click(apply());
  expect(onApply).toHaveBeenCalledWith([deploy]);
});

it('no longer offers a skill that was removed in Settings', async () => {
  vi.mocked(listSkills).mockResolvedValueOnce([review, deploy]);
  vi.mocked(getSkill).mockResolvedValue({ ...review, instructions: '' });
  vi.mocked(deleteSkill).mockResolvedValue(undefined);
  const settings = render(<SkillsSection />);
  fireEvent.click(await screen.findByRole('button', { name: 'Manage Review' }));
  fireEvent.click(screen.getByRole('menuitem', { name: 'Remove skill' }));
  fireEvent.click(await screen.findByRole('button', { name: 'Confirm removal' }));
  await waitFor(() => expect(screen.queryByText('Review')).not.toBeInTheDocument());
  settings.unmount();

  vi.mocked(listSkills).mockReturnValue(new Promise(() => undefined));
  picker();
  expect(shown()).toEqual(['Deploy']);
});

it('keeps the last skills when they cannot be read again, says so, and tries again', async () => {
  await openedOnce([review]);
  vi.mocked(listSkills).mockRejectedValueOnce(new Error('The service is away.'));
  picker([review]);
  expect(await screen.findByRole('alert')).toHaveTextContent('The service is away.');
  expect(shown()).toEqual(['Review']);
  expect(apply()).toBeEnabled();

  const again = deferred<SkillSummaryApi[]>();
  vi.mocked(listSkills).mockReturnValueOnce(again.promise);
  const retry = screen.getByRole('button', { name: 'Retry' });
  press(retry);
  expectWaiting(retry, listSkills, 3);
  expect(shown()).toEqual(['Review']);
  await act(async () => again.resolve([review, deploy]));
  expect(screen.queryByRole('alert')).not.toBeInTheDocument();
  expect(shown()).toEqual(['Review', 'Deploy']);
});

it('has nothing to apply while the first list cannot be read', async () => {
  vi.mocked(listSkills).mockRejectedValueOnce(new Error('The service is away.'));
  picker();
  expect(await screen.findByRole('alert')).toHaveTextContent('The service is away.');
  expect(screen.queryByText('No skills')).not.toBeInTheDocument();
  expect(apply()).toBeDisabled();
});
