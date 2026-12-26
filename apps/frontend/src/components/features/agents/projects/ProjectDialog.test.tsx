// @vitest-environment jsdom
import '@testing-library/jest-dom/vitest';

import { cleanup, fireEvent, render, screen, waitFor } from '@testing-library/react';
import { afterEach, beforeEach, describe, expect, it, vi } from 'vitest';
import { LocaleProvider } from '@/components/providers/LocaleProvider';
import { LOCALE_STORAGE_KEY } from '@/lib/i18n/locales';
import {
  createNamedProject,
  getNamedProjectEnvironment,
  saveNamedProjectEnvironment,
  type NamedProjectApi,
} from '@/lib/api/projects';
import { namedProjectKey } from '@/lib/temporaryWorkspace';
import { RepositoryPicker } from '../composer/RepositoryPicker';
import { GitRepoFilterBar } from '../job-detail/GitRepoFilterBar';
import { ProjectDialog } from './ProjectDialog';

vi.mock('@/lib/api/projects', () => ({
  createNamedProject: vi.fn(),
  updateNamedProject: vi.fn(),
  deleteNamedProject: vi.fn(),
  listNamedProjects: vi.fn(),
  getNamedProject: vi.fn(),
  getNamedProjectEnvironment: vi.fn(),
  saveNamedProjectEnvironment: vi.fn(),
  onNamedProjectsChanged: vi.fn(() => () => {}),
  announceNamedProjectsChanged: vi.fn(),
}));

const SAMPLE_PROJECT: NamedProjectApi = {
  id: 'aproj_a1b2c3d4e5f6a1b2',
  name: 'Checkout Stack',
  revision: 1,
  repositories: [
    { repo: 'org-a/api', mount_path: 'org-a__api', ordinal: 0 },
    { repo: 'org-b/api', mount_path: 'org-b__api', ordinal: 1 },
  ],
  task_count: 1,
  active_count: 0,
  last_activity_at: null,
  created_at: null,
  updated_at: null,
};

beforeEach(() => {
  vi.resetAllMocks();
  localStorage.clear();
  localStorage.setItem(LOCALE_STORAGE_KEY, 'en');
});
afterEach(cleanup);

describe('Named Project UI components', () => {
  it('creates a multi-repo project with auto-disambiguated mounts and custom alias override', async () => {
    vi.mocked(createNamedProject).mockResolvedValue(SAMPLE_PROJECT);
    const onSaved = vi.fn();
    const onClose = vi.fn();

    render(
      <LocaleProvider>
        <ProjectDialog
          availableRepos={['org-a/api', 'org-b/api', 'org-a/web']}
          onSaved={onSaved}
          onClose={onClose}
        />
      </LocaleProvider>,
    );

    fireEvent.change(screen.getByPlaceholderText('e.g. Checkout Stack'), {
      target: { value: 'Checkout Stack' },
    });
    fireEvent.click(screen.getByRole('button', { name: 'org-a/api' }));
    fireEvent.click(screen.getByRole('button', { name: 'org-b/api' }));

    const aliasA = screen.getByLabelText('Mount directory for org-a/api') as HTMLInputElement;
    const aliasB = screen.getByLabelText('Mount directory for org-b/api') as HTMLInputElement;
    expect(aliasA.placeholder).toBe('org-a__api');
    expect(aliasB.placeholder).toBe('org-b__api');

    fireEvent.change(aliasB, { target: { value: 'payments_api' } });
    fireEvent.click(screen.getByRole('button', { name: 'Create project' }));

    await waitFor(() =>
      expect(createNamedProject).toHaveBeenCalledWith({
        name: 'Checkout Stack',
        repositories: [{ repo: 'org-a/api' }, { repo: 'org-b/api', mount_path: 'payments_api' }],
      }),
    );
    expect(onSaved).toHaveBeenCalledWith(SAMPLE_PROJECT);
    expect(onClose).toHaveBeenCalled();
  });

  it('loads and saves the built-in 1:1 Project Environment tab with inherited Global Variables', async () => {
    vi.mocked(getNamedProjectEnvironment).mockResolvedValue({
      environment: {
        id: null,
        repo: null,
        name: 'Checkout Stack',
        revision: 0,
        setup_script: '',
        start_script: '',
        verify_script: '',
        update_script: '',
        actions: [],
        variables: [],
      },
      globals: {
        id: 'env_global',
        repo: null,
        name: 'Global',
        revision: 1,
        setup_script: '',
        start_script: '',
        verify_script: '',
        update_script: '',
        actions: [],
        variables: [
          {
            name: 'GLOBAL_REGION',
            secret: false,
            is_set: true,
            phase: 'both',
            value: 'us-east-1',
            updated_at: '2026-01-01T00:00:00Z',
          },
        ],
      },
    });
    vi.mocked(saveNamedProjectEnvironment).mockImplementation(async (_id, payload) => ({
      environment: {
        id: 'env_proj',
        repo: null,
        name: 'Checkout Stack',
        revision: 1,
        setup_script: payload.setup_script,
        start_script: payload.start_script,
        verify_script: payload.verify_script,
        update_script: payload.update_script ?? '',
        actions: payload.actions,
        variables: [],
      },
      globals: {
        id: 'env_global',
        repo: null,
        name: 'Global',
        revision: 1,
        setup_script: '',
        start_script: '',
        verify_script: '',
        update_script: '',
        actions: [],
        variables: [],
      },
    }));

    render(
      <LocaleProvider>
        <ProjectDialog
          project={SAMPLE_PROJECT}
          availableRepos={['org-a/api', 'org-b/api']}
          initialTab="environment"
          onClose={vi.fn()}
        />
      </LocaleProvider>,
    );

    expect(await screen.findByText('GLOBAL_REGION')).toBeInTheDocument();
    fireEvent.click(screen.getByRole('tab', { name: 'Scripts' }));
    const installBox = screen.getByRole('textbox', { name: 'Install script' });
    fireEvent.change(installBox, { target: { value: 'cd /workspace/org-a__api && make build' } });
    fireEvent.click(screen.getByRole('button', { name: 'Save environment' }));

    await waitFor(() =>
      expect(saveNamedProjectEnvironment).toHaveBeenCalledWith(
        SAMPLE_PROJECT.id,
        expect.objectContaining({
          revision: 0,
          setup_script: 'cd /workspace/org-a__api && make build',
        }),
      ),
    );
  });

  it('lists Named Projects above single repositories in RepositoryPicker and renders GitRepoFilterBar pills', () => {
    const onChange = vi.fn();
    render(
      <LocaleProvider>
        <RepositoryPicker
          repos={['org-a/api', 'org-b/api']}
          namedProjects={[SAMPLE_PROJECT]}
          value={namedProjectKey(SAMPLE_PROJECT.id)}
          onChange={onChange}
          open
          onOpenChange={vi.fn()}
          onRefresh={vi.fn()}
          refreshing={false}
          onCreate={vi.fn()}
          onCreateProject={vi.fn()}
          createDisabled={false}
          disconnected={false}
        />
        <GitRepoFilterBar
          pills={[
            { mountPath: 'org-a__api', repo: 'org-a/api', count: 2 },
            { mountPath: 'org-b__api', repo: 'org-b/api', count: 1 },
          ]}
          totalCount={3}
          selected={null}
          onSelect={vi.fn()}
        />
      </LocaleProvider>,
    );

    const projectOption = screen.getByRole('button', { name: 'Checkout Stack' });
    expect(projectOption).toHaveAttribute('aria-current', 'true');
    fireEvent.click(projectOption);
    expect(onChange).toHaveBeenCalledWith(namedProjectKey(SAMPLE_PROJECT.id));

    expect(screen.getByRole('button', { name: 'All (3)' })).toHaveAttribute('aria-pressed', 'true');
    expect(screen.getByRole('button', { name: /org-a__api/ })).toBeInTheDocument();
  });
});
