// @vitest-environment jsdom
import { answerQueue } from '@/test/jobDetailPage';
import { displayJob } from '@/test/displayJob';
import '@testing-library/jest-dom/vitest';

import { act, cleanup, fireEvent, render, screen, waitFor, within } from '@testing-library/react';
import { afterEach, expect, it, vi } from 'vitest';

import { cancelAgentJob } from '@/lib/api/agents';
import { listSkills } from '@/lib/api/skills';
import { JobDetail } from './JobDetail';

answerQueue('job-running', 'running', { mid_turn_input_supported: true });

const skillLoad = vi.hoisted(() => {
  let resolve!: () => void;
  const pending = new Promise<void>((done) => {
    resolve = done;
  });
  return { pending, resolve };
});

vi.mock('@/components/features/agents/skills/SkillPicker', async (importOriginal) => {
  await skillLoad.pending;
  return importOriginal<typeof import('@/components/features/agents/skills/SkillPicker')>();
});
// What the mock hands over once it may: loaded here, so that no wait below includes it.
await vi.importActual('@/components/features/agents/skills/SkillPicker');

const job = displayJob({
  id: 'job-running',
  threadId: 'thread-running',
  state: 'running',
});

afterEach(() => cleanup());

it('owns focus and Escape while the skills dialog downloads without stopping the running job', async () => {
  render(<JobDetail job={job} />);
  const opener = screen.getByRole('button', { name: 'Add to message' });
  const openSkills = () => {
    opener.focus();
    fireEvent.click(opener);
    fireEvent.click(screen.getByRole('menuitem', { name: /Skills\s*0/ }));
  };

  openSkills();
  let dialog = screen.getByRole('dialog', { name: 'Skills' });
  expect(within(dialog).getByRole('status')).toHaveTextContent('Loading');
  expect(dialog).toContainElement(document.activeElement as HTMLElement);
  expect(listSkills).not.toHaveBeenCalled();
  fireEvent.keyDown(document.activeElement!, { key: 'Escape' });
  expect(screen.queryByRole('dialog')).not.toBeInTheDocument();
  expect(cancelAgentJob).not.toHaveBeenCalled();

  openSkills();
  dialog = screen.getByRole('dialog', { name: 'Skills' });
  fireEvent.click(within(dialog).getByRole('button', { name: 'Cancel' }));
  expect(screen.queryByRole('dialog')).not.toBeInTheDocument();
  expect(cancelAgentJob).not.toHaveBeenCalled();

  openSkills();
  await act(async () => {
    skillLoad.resolve();
    await skillLoad.pending;
  });
  await screen.findByRole('button', { name: 'Apply' });
  // The dialog asks for the list in an effect, which React can run after the
  // button first appears.
  await waitFor(() => expect(listSkills).toHaveBeenCalledTimes(1));
  fireEvent.keyDown(document.activeElement!, { key: 'Escape' });
  expect(screen.queryByRole('dialog')).not.toBeInTheDocument();
  expect(cancelAgentJob).not.toHaveBeenCalled();
});
