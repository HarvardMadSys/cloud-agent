// @vitest-environment jsdom
import '@testing-library/jest-dom/vitest';
import { cleanup, render, screen } from '@testing-library/react';
import { afterEach, describe, expect, it } from 'vitest';

import type { AgentAdminSettings } from '@/lib/api/adminSettings';
import GitHubAppSetupCard from './GitHubAppSetupCard';

function snapshot(
  values: Record<string, string>,
  missing: string[] = [],
): AgentAdminSettings {
  return {
    revision: 1,
    definitions: [],
    values,
    secret_configured: {},
    bootstrap: [],
    setup: {
      required: false,
      bootstrap_missing: [],
      groups: [
        {
          key: 'github',
          label: 'GitHub account connections',
          required: false,
          configured: missing.length === 0,
          needs_setup: missing.length > 0,
          missing: missing.map((label) => ({ key: label, label })),
        },
      ],
    },
  };
}

afterEach(cleanup);

describe('GitHubAppSetupCard', () => {
  it('offers creating the App with a full page load to the setup page', () => {
    render(<GitHubAppSetupCard snapshot={snapshot({ github_app_id: '' })} />);

    expect(screen.getByText(/Not set up/)).toBeInTheDocument();
    expect(screen.getByRole('link', { name: 'Create the GitHub App' })).toHaveAttribute(
      'href',
      '/admin/settings/github-app',
    );
  });

  it('names the configured App, its installation page and what is still missing', () => {
    render(
      <GitHubAppSetupCard
        snapshot={snapshot(
          {
            github_app_id: '4436561',
            github_app_install_url: 'https://github.com/apps/example/installations/new',
          },
          ['GitHub App private key'],
        )}
      />,
    );

    expect(screen.getByText(/Uses GitHub App 4436561/)).toBeInTheDocument();
    expect(screen.getByRole('link', { name: 'Installation page' })).toHaveAttribute(
      'href',
      'https://github.com/apps/example/installations/new',
    );
    expect(screen.getByText('Still missing: GitHub App private key.')).toBeInTheDocument();
    expect(screen.getByRole('link', { name: 'Replace the GitHub App' })).toBeInTheDocument();
  });

  it('renders nothing before the settings load', () => {
    const { container } = render(<GitHubAppSetupCard snapshot={null} />);
    expect(container).toBeEmptyDOMElement();
  });
});
