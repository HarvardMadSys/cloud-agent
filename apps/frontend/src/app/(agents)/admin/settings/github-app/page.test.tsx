// @vitest-environment jsdom
import '@testing-library/jest-dom/vitest';
import { cleanup, fireEvent, render, screen, waitFor } from '@testing-library/react';
import { afterEach, beforeEach, describe, expect, it, vi } from 'vitest';

import { getAgentAdminSettings, type AgentAdminSettings } from '@/lib/api/adminSettings';
import {
  finishGitHubAppManifest,
  postManifestToGitHub,
  startGitHubAppManifest,
} from '@/lib/api/adminGitHubApp';
import { appQueryClient } from '@/lib/query/appQueryClient';
import { adminSettingsQuery } from '../../adminReads';
import GitHubAppSetupPage from './page';

const search = vi.hoisted(() => ({ value: '' }));
const permissions = vi.hoisted(() => ({ value: ['agent.use', 'agent.admin'] }));
vi.mock('next/navigation', () => ({
  useSearchParams: () => new URLSearchParams(search.value),
}));
vi.mock('@/components/providers', () => ({
  useAuth: () => ({
    state: {
      user: { id: 'admin-a', agent_access: { allowed: true, permissions: permissions.value } },
    },
  }),
}));
vi.mock('@/lib/api/adminSettings', () => ({ getAgentAdminSettings: vi.fn() }));
vi.mock('@/lib/api/adminGitHubApp', async (original) => ({
  ...(await original<typeof import('@/lib/api/adminGitHubApp')>()),
  startGitHubAppManifest: vi.fn(),
  finishGitHubAppManifest: vi.fn(),
  postManifestToGitHub: vi.fn(),
}));

function snapshot(values: Record<string, string>): AgentAdminSettings {
  return { revision: 3, definitions: [], values, secret_configured: {} };
}

const STARTED = {
  action_url: 'https://github.com/organizations/example-org/settings/apps/new?state=s1',
  manifest: '{"name":"Example Agents"}',
};

beforeEach(() => {
  search.value = '';
  permissions.value = ['agent.use', 'agent.admin'];
  window.sessionStorage.clear();
  vi.mocked(getAgentAdminSettings).mockResolvedValue(
    snapshot({ 'site.app_name': 'Example', github_app_id: '' }),
  );
  vi.mocked(startGitHubAppManifest).mockResolvedValue(STARTED);
});

afterEach(() => {
  cleanup();
  vi.clearAllMocks();
});

describe('creating the App', () => {
  it('posts the manifest the server built for the organization chosen', async () => {
    render(<GitHubAppSetupPage />);

    const name = await screen.findByLabelText('App name');
    expect(name).toHaveValue('Example Agents');
    fireEvent.change(screen.getByLabelText('Organization login'), {
      target: { value: ' example-org ' },
    });
    fireEvent.click(screen.getByRole('button', { name: 'Continue on GitHub' }));

    await waitFor(() => expect(postManifestToGitHub).toHaveBeenCalledWith(STARTED));
    expect(startGitHubAppManifest).toHaveBeenCalledWith({
      name: 'Example Agents',
      organization: 'example-org',
      public: true,
      replace: false,
    });
  });

  it('refuses an organization login of only spaces rather than use the admin’s own account', async () => {
    render(<GitHubAppSetupPage />);

    await screen.findByLabelText('App name');
    fireEvent.change(screen.getByLabelText('Organization login'), { target: { value: '   ' } });
    fireEvent.click(screen.getByRole('button', { name: 'Continue on GitHub' }));

    expect(await screen.findByRole('alert')).toHaveTextContent(
      'Enter the organization’s GitHub login, such as my-org.',
    );
    expect(startGitHubAppManifest).not.toHaveBeenCalled();
    expect(postManifestToGitHub).not.toHaveBeenCalled();
  });

  it('creates it on the administrator’s own account, private when asked', async () => {
    render(<GitHubAppSetupPage />);

    await screen.findByLabelText('App name');
    fireEvent.click(screen.getByLabelText('My own GitHub account'));
    fireEvent.click(screen.getByLabelText(/Any GitHub account can install it/));
    fireEvent.click(screen.getByRole('button', { name: 'Continue on GitHub' }));

    await waitFor(() =>
      expect(startGitHubAppManifest).toHaveBeenCalledWith(
        expect.objectContaining({ organization: '', public: false }),
      ),
    );
  });

  it('replaces a configured App only once the administrator confirms', async () => {
    vi.mocked(getAgentAdminSettings).mockResolvedValue(snapshot({ github_app_id: '77' }));
    render(<GitHubAppSetupPage />);

    expect(await screen.findByText(/already uses GitHub App 77/)).toBeInTheDocument();
    fireEvent.change(screen.getByLabelText('Organization login'), { target: { value: 'org' } });
    const submit = screen.getByRole('button', { name: 'Continue on GitHub' });
    expect(submit).toBeDisabled();
    fireEvent.click(screen.getByLabelText('Replace the current App'));
    fireEvent.click(submit);

    await waitFor(() =>
      expect(startGitHubAppManifest).toHaveBeenCalledWith(
        expect.objectContaining({ replace: true }),
      ),
    );
  });

  it('shows the server’s refusal and stays on the page', async () => {
    vi.mocked(startGitHubAppManifest).mockRejectedValue(new Error('Set the Web app URL first.'));
    render(<GitHubAppSetupPage />);

    await screen.findByLabelText('App name');
    fireEvent.click(screen.getByLabelText('My own GitHub account'));
    fireEvent.click(screen.getByRole('button', { name: 'Continue on GitHub' }));

    expect(await screen.findByRole('alert')).toHaveTextContent('Set the Web app URL first.');
    expect(postManifestToGitHub).not.toHaveBeenCalled();
  });

  it('is for administrators only', () => {
    permissions.value = ['agent.use'];
    render(<GitHubAppSetupPage />);

    expect(screen.getByRole('alert')).toHaveTextContent('Only administrators');
    expect(getAgentAdminSettings).not.toHaveBeenCalled();
  });
});

describe('coming back from GitHub', () => {
  it('saves the App once and offers its installation page', async () => {
    search.value = 'code=c1&state=s1';
    vi.mocked(finishGitHubAppManifest).mockResolvedValue({
      app_id: 4436561,
      slug: 'example-agents',
      name: 'Example Agents',
      owner: 'example-org',
      html_url: 'https://github.com/apps/example-agents',
      install_url: 'https://github.com/apps/example-agents/installations/new',
      coauthor: '',
      revision: 4,
    });
    render(<GitHubAppSetupPage />);

    expect(await screen.findByText('Example Agents is set up')).toBeInTheDocument();
    expect(finishGitHubAppManifest).toHaveBeenCalledTimes(1);
    expect(finishGitHubAppManifest).toHaveBeenCalledWith('c1', 's1');
    expect(screen.getByRole('link', { name: 'Install the App' })).toHaveAttribute(
      'href',
      'https://github.com/apps/example-agents/installations/new',
    );
    expect(getAgentAdminSettings).not.toHaveBeenCalled();
  });

  it('has the settings that other admin pages show read again', async () => {
    search.value = 'code=c1&state=s2';
    const { queryKey } = adminSettingsQuery(undefined);
    appQueryClient.setQueryData(queryKey, snapshot({ github_app_id: '' }));
    vi.mocked(finishGitHubAppManifest).mockRejectedValue(new Error('No answer'));
    render(<GitHubAppSetupPage />);

    // The server may have saved the App even so.
    expect(await screen.findByRole('alert')).toHaveTextContent('No answer');
    expect(appQueryClient.getQueryState(queryKey)?.isInvalidated).toBe(true);
  });

  it('says why nothing was saved', async () => {
    search.value = 'code=c1&state=s1';
    vi.mocked(finishGitHubAppManifest).mockRejectedValue(
      new Error('This setup link expired or was already used.'),
    );
    render(<GitHubAppSetupPage />);

    expect(await screen.findByRole('alert')).toHaveTextContent('expired or was already used');
  });
});

describe('postManifestToGitHub', () => {
  it('posts to GitHub alone', async () => {
    const actual = await vi.importActual<typeof import('@/lib/api/adminGitHubApp')>(
      '@/lib/api/adminGitHubApp',
    );
    const submit = vi.spyOn(HTMLFormElement.prototype, 'submit').mockImplementation(() => {});

    expect(() =>
      actual.postManifestToGitHub({ action_url: 'https://evil.example/apps/new', manifest: '{}' }),
    ).toThrow();
    expect(submit).not.toHaveBeenCalled();

    actual.postManifestToGitHub(STARTED);
    const form = document.querySelector('form');
    expect(form?.method).toBe('post');
    expect(form?.action).toBe(STARTED.action_url);
    expect(form?.querySelector<HTMLInputElement>('input[name="manifest"]')?.value).toBe(
      STARTED.manifest,
    );
    expect(submit).toHaveBeenCalledTimes(1);
    submit.mockRestore();
  });
});
