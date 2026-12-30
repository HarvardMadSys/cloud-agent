// @vitest-environment jsdom
import '@testing-library/jest-dom/vitest';
import { act, cleanup, render, screen } from '@testing-library/react';
import { Suspense, useState } from 'react';
import { afterEach, beforeAll, beforeEach, expect, it, vi } from 'vitest';
import { onTaskPage } from '@/components/features/agents/conversation/turnAddress';
import { openSection } from '@/components/features/agents/sectionOpening';
import { openTask, resetTaskOpenings } from '@/components/features/agents/taskOpening';
import { DeferredAdminOutline } from './admin/DeferredAdminOutline';
import { DeferredArchiveOutline } from './DeferredArchiveOutline';
import { SectionStage } from './SectionStage';
// Loaded on first use: here before the first test, so that no wait includes it.
import './admin/AdminOutline';
import '@/components/features/agents/sidebar/ArchiveOutline';
import '@/components/features/agents/job-detail/TaskOpeningView';

const router = vi.hoisted(() => ({ push: vi.fn() }));
/** The route the router is at, which stays while a section is on its way. */
let segments: string[] = [];
vi.mock('next/navigation', () => ({
  useRouter: () => router,
  useSelectedLayoutSegments: () => segments,
  usePathname: () => window.location.pathname,
}));

/** The routes whose payload has arrived; a page of another one suspends, as Next's router does. */
const arrived = new Map<string, true | Promise<void>>();
const arrivals = new Map<string, () => void>();

function hold(route: string) {
  arrived.set(route, new Promise<void>((resolve) => arrivals.set(route, resolve)));
}

async function arrive(route: string) {
  await act(async () => {
    arrived.set(route, true);
    arrivals.get(route)?.();
  });
}

function RoutePage({ route }: { route: string }) {
  const state = arrived.get(route);
  if (state instanceof Promise) throw state;
  return <h1>The page at {route}</h1>;
}

function Shell() {
  const [route, setRoute] = useState('/ajob_1');
  router.push.mockImplementation(setRoute);
  return (
    <main id="agents-workspace">
      <Suspense>
        <SectionStage>
          <RoutePage route={route} />
        </SectionStage>
      </Suspense>
    </main>
  );
}

const heading = () => screen.getByRole('heading', { level: 1 }).textContent;

// The shell downloads the first once it knows an administrator, before a link to Admin can be
// pressed, and the second once it is idle.
beforeAll(() => DeferredAdminOutline.load());
beforeAll(() => DeferredArchiveOutline.load());
beforeEach(() => {
  Element.prototype.scrollTo = vi.fn();
  segments = ['ajob_1'];
  arrived.clear();
  for (const route of ['/settings/memory', '/admin/users', '/archived', '/ajob_2']) hold(route);
});
afterEach(() => {
  cleanup();
  act(() => resetTaskOpenings());
});

it('draws a section from the click until its route is here', async () => {
  render(<Shell />);
  expect(heading()).toBe('The page at /ajob_1');
  act(() => void openSection('/settings/memory'));
  expect(heading()).toBe('Memory');
  expect(screen.getByRole('status')).toHaveTextContent('Loading…');
  await arrive('/settings/memory');
  expect(heading()).toBe('The page at /settings/memory');
});

it('draws the newest of several sections clicked', async () => {
  render(<Shell />);
  act(() => void openSection('/settings/memory'));
  act(() => void openSection('/admin/users'));
  expect(heading()).toBe('Users');
  await arrive('/settings/memory');
  expect(heading()).toBe('Users');
  await arrive('/admin/users');
  expect(heading()).toBe('The page at /admin/users');
});

it('draws a task opened after the section in its place', async () => {
  render(<Shell />);
  act(() => void openSection('/archived'));
  expect(heading()).toBe('Archived tasks');
  act(() => openTask({ jobId: 'ajob_2', title: 'The other task' }));
  expect(await screen.findByRole('heading', { name: 'The other task' })).toBeInTheDocument();
  expect(screen.queryByRole('heading', { name: 'Archived tasks' })).toBeNull();
  await arrive('/archived');
  expect(heading()).toBe('The page at /archived');
});

it('keeps the section until a task that the task page shows at once is there', async () => {
  render(<Shell />);
  act(() => void openSection('/archived'));
  // The outline hides the page, and the router is still at its route: it can move by itself.
  expect(onTaskPage()).toBe(true);
  act(() => openTask({ jobId: 'ajob_2', title: 'The other task', shown: true }));
  expect(heading()).toBe('Archived tasks');
  expect(screen.queryByRole('heading', { name: 'The other task' })).toBeNull();
  await arrive('/archived');
});

it('draws such a task when only its own route can show it', async () => {
  segments = [];
  render(<Shell />);
  act(() => void openSection('/archived'));
  expect(onTaskPage()).toBe(false);
  act(() => openTask({ jobId: 'ajob_2', title: 'The other task', shown: true }));
  expect(await screen.findByRole('heading', { name: 'The other task' })).toBeInTheDocument();
  await arrive('/archived');
});
