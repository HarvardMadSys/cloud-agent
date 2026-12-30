// @vitest-environment jsdom
import { act, cleanup, renderHook, waitFor } from '@testing-library/react';
import { afterEach, beforeEach, expect, it, vi } from 'vitest';

import { clearAccountResources } from '@/components/features/profile/accountResource';
import { listSkills, type SkillSummaryApi } from '@/lib/api/skills';
import { deferred } from '@/test/deferred';
import { skills as skillsRead } from '../composerReads';
import { useSkillLibrary } from './useSkillLibrary';

vi.mock('@/lib/api/skills', () => ({ listSkills: vi.fn() }));

beforeEach(() => void vi.mocked(listSkills).mockReset());
afterEach(cleanup);

function skill(name: string, default_enabled = true) {
  return { id: name.length, name, default_enabled } as SkillSummaryApi;
}

async function kept(...skills: SkillSummaryApi[]) {
  vi.mocked(listSkills).mockResolvedValueOnce(skills);
  const view = renderHook(() => useSkillLibrary('alice'));
  await waitFor(() => expect(view.result.current.loading).toBe(false));
  view.unmount();
}

it('shows the last answer at once and the new one when it lands', async () => {
  await kept(skill('review'));
  const now = deferred<SkillSummaryApi[]>();
  vi.mocked(listSkills).mockReturnValueOnce(now.promise);
  const { result } = renderHook(() => useSkillLibrary('alice'));
  expect(result.current).toMatchObject({ loading: false, skills: [{ name: 'review' }] });
  await act(async () => now.resolve([skill('review'), skill('deploy')]));
  await waitFor(() => expect(result.current.skills).toHaveLength(2));
});

it('does not let a read sent before a change put the old skills back', async () => {
  await kept(skill('review'));
  const early = deferred<SkillSummaryApi[]>();
  vi.mocked(listSkills)
    .mockReturnValueOnce(early.promise)
    .mockResolvedValueOnce([skill('review', false)]);
  const { result } = renderHook(() => useSkillLibrary('alice'));
  act(() => result.current.setSkills(() => [skill('review', false)]));
  await act(async () => early.resolve([skill('review', true)]));
  await waitFor(() => expect(result.current.skills[0].default_enabled).toBe(false));
  expect(listSkills).toHaveBeenCalledTimes(3);
});

it('shows no kept skills beside a failed read, nor to another account or a new session', async () => {
  await kept(skill('review'));
  vi.mocked(listSkills).mockRejectedValueOnce(new Error('down'));
  const { result, unmount } = renderHook(() => useSkillLibrary('alice'));
  await waitFor(() => expect(result.current.error).not.toBeNull());
  expect(result.current.skills).toEqual([]);
  unmount();

  await kept(skill('review'));
  vi.mocked(listSkills).mockReturnValue(new Promise(() => {}));
  expect(renderHook(() => useSkillLibrary('bob')).result.current.skills).toEqual([]);
  clearAccountResources();
  expect(renderHook(() => useSkillLibrary('alice')).result.current.skills).toEqual([]);
});

/** The cache tells its views of a change in a task of its own. */
const told = () => act(() => new Promise<void>((done) => setTimeout(done, 0)));

it('keeps the skills it has read when the picker beside it cannot read them again', async () => {
  vi.mocked(listSkills).mockResolvedValueOnce([skill('review')]);
  const { result } = renderHook(() => useSkillLibrary('alice'));
  await waitFor(() => expect(result.current.skills).toHaveLength(1));
  vi.mocked(listSkills).mockRejectedValueOnce(new Error('down'));
  await act(() => skillsRead.read('alice').catch(() => null));
  await told();
  expect(result.current).toMatchObject({
    error: null,
    loading: false,
    skills: [{ name: 'review' }],
  });

  const again = deferred<SkillSummaryApi[]>();
  vi.mocked(listSkills).mockReturnValueOnce(again.promise);
  act(() => void skillsRead.retry('alice'));
  await told();
  expect(result.current).toMatchObject({ error: null, loading: false });
  await act(async () => again.resolve([skill('deploy')]));
  await waitFor(() => expect(result.current.skills).toMatchObject([{ name: 'deploy' }]));
});
