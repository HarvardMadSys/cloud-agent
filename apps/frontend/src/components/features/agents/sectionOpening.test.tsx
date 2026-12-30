// @vitest-environment jsdom
import '@testing-library/jest-dom/vitest';
import { act, cleanup, fireEvent, render, renderHook, screen } from '@testing-library/react';
import { afterEach, beforeEach, describe, expect, it, vi } from 'vitest';
import { SectionLink } from './SectionLink';
import {
  openSection,
  provideSectionNavigation,
  returnToPage,
  settleSectionOpening,
  useSectionPath,
  useTaskSinceSection,
} from './sectionOpening';
import { openTask, resetTaskOpenings, useTaskOpening } from './taskOpening';

const linkStopped = vi.hoisted(() => vi.fn());
vi.mock('next/navigation', () => ({ usePathname: () => window.location.pathname }));
// jsdom has no router, so the anchor calls what Next's link calls before it navigates.
vi.mock('next/link', () => ({
  default: ({
    prefetch,
    onNavigate,
    ...props
  }: React.ComponentProps<'a'> & {
    prefetch?: boolean;
    onNavigate?: (event: { preventDefault: () => void }) => void;
  }) => (
    <a
      {...props}
      data-prefetch={String(prefetch)}
      onClick={(event) => {
        event.preventDefault();
        onNavigate?.({ preventDefault: linkStopped });
      }}
    />
  ),
}));

const navigate = vi.fn();
let stop = () => undefined as void;

beforeEach(() => {
  window.history.replaceState(null, '', '/settings/account');
  stop = provideSectionNavigation(navigate);
});
afterEach(() => {
  cleanup();
  act(() => {
    stop();
    resetTaskOpenings();
  });
  vi.clearAllMocks();
});

describe('opening a section', () => {
  it('marks its address from the click until the router has settled', () => {
    const path = renderHook(() => useSectionPath());
    expect(path.result.current).toBe('/settings/account');
    act(() => void openSection('/settings/memory'));
    expect(path.result.current).toBe('/settings/memory');
    expect(navigate).toHaveBeenCalledWith('/settings/memory');
    act(() => void openSection('/settings/teams'));
    expect(path.result.current).toBe('/settings/teams');
    act(settleSectionOpening);
    expect(path.result.current).toBe('/settings/account');
  });

  it.each([
    ['its link', openSection],
    ['another link', returnToPage],
  ])('gives up the task on its way when %s leads to the page still shown', (_, follow) => {
    const task = renderHook(() => useTaskOpening());
    act(() => openTask({ jobId: 'job', title: 'Job' }));
    act(() => void follow('/settings/memory'));
    expect(task.result.current?.jobId).toBe('job');
    act(() => void follow('/settings/account'));
    expect(task.result.current).toBeNull();
  });

  it('goes back to the page still shown when that one is clicked', () => {
    const path = renderHook(() => useSectionPath());
    act(() => void openSection('/settings/memory'));
    navigate.mockClear();
    let taken: boolean | undefined;
    act(() => {
      taken = openSection('/settings/account');
    });
    // The link navigates by itself, which ends the move to the other page.
    expect(taken).toBe(false);
    expect(navigate).not.toHaveBeenCalled();
    expect(path.result.current).toBe('/settings/account');
  });

  it('takes the reader back when another link leads to the page still shown', () => {
    const path = renderHook(() => useSectionPath());
    act(() => void openSection('/settings/memory'));
    act(() => returnToPage('/'));
    expect(path.result.current).toBe('/settings/memory');
    act(() => returnToPage('/settings/account'));
    expect(path.result.current).toBe('/settings/account');
  });

  it('leaves the link to the browser where nothing would draw the section', () => {
    stop();
    expect(openSection('/settings/memory')).toBe(false);
    expect(navigate).not.toHaveBeenCalled();
  });

  it('tells a task opened since the click from one opened before it', () => {
    act(() => openTask({ jobId: 'a', title: 'Task a' }));
    const task = renderHook(() => useTaskSinceSection());
    act(() => void openSection('/archived'));
    expect(task.result.current).toBeNull();
    act(() => openTask({ jobId: 'b', title: 'Task b' }));
    expect(task.result.current).toMatchObject({ jobId: 'b' });
    act(() => void openSection('/archived'));
    expect(task.result.current).toBeNull();
  });
});

it('a section link asks for the whole payload ahead and opens the section itself', () => {
  render(<SectionLink href="/archived">Archived</SectionLink>);
  const link = screen.getByRole('link', { name: 'Archived' });
  expect(link).toHaveAttribute('data-prefetch', 'true');
  fireEvent.click(link);
  expect(navigate).toHaveBeenCalledWith('/archived');
  expect(linkStopped).toHaveBeenCalledOnce();
});
