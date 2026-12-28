// @vitest-environment jsdom

import { cleanup, render } from '@testing-library/react';
import { afterEach, describe, expect, it } from 'vitest';
import { WorkplaceFact, workplaceName, workplaceTitle } from './workplace';

afterEach(cleanup);

const none = { repo: null, project_name: null, project_repositories: [] };
const project = {
  repo: null,
  project_name: 'Checkout',
  project_repositories: ['org/api', 'org/web'],
};

describe('where a chat works', () => {
  it('names a repository, a project and a chat without either', () => {
    expect(workplaceName({ ...none, repo: 'lab/scratchpad' })).toBe('scratchpad');
    expect(workplaceTitle({ ...none, repo: 'lab/scratchpad' })).toBe('lab/scratchpad');
    expect(workplaceName(project)).toBe('Checkout');
    expect(workplaceTitle(project)).toBe('Project Checkout: org/api, org/web');
    expect(workplaceName(none)).toBe('Scratch');
    expect(workplaceTitle(none)).toBe('Scratch');
  });

  it("shows a project's repositories in the facts of a chat", () => {
    const text = (of: Parameters<typeof workplaceName>[0]) =>
      render(<WorkplaceFact of={of} />).container.textContent;
    expect(text(project)).toBe('Project Checkout: org/api, org/web');
    expect(text(none)).toBe('None (Scratch)');
  });

  it('shows the repository when the API is too old to tell the project', () => {
    const text = (of: Parameters<typeof workplaceName>[0]) =>
      render(<WorkplaceFact of={of} />).container.textContent;
    expect(workplaceName({ repo: 'lab/scratchpad' })).toBe('scratchpad');
    expect(workplaceTitle({ repo: 'lab/scratchpad' })).toBe('lab/scratchpad');
    expect(text({ repo: 'lab/scratchpad' })).toBe('lab/scratchpad');
    expect(workplaceName({ repo: null })).toBe('Scratch');
    expect(text({ repo: null })).toBe('None (Scratch)');
    expect(workplaceTitle({ repo: null, project_name: 'Checkout' })).toBe('Project Checkout: ');
  });
});
