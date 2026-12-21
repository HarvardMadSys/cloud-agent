// @vitest-environment jsdom
import '@testing-library/jest-dom/vitest';

import { cleanup, render, screen } from '@testing-library/react';
import { afterEach, describe, expect, it } from 'vitest';

import { SettingHelp, guideUrl } from './SettingHelp';

afterEach(cleanup);

describe('guideUrl', () => {
  it('names the published page built from a guide under docs/developer', () => {
    expect(guideUrl('operations.md#database-backup-download')).toBe(
      'https://doc.agent.hybridinference.org/operations.html#database-backup-download',
    );
    expect(guideUrl('configuration.md')).toBe(
      'https://doc.agent.hybridinference.org/configuration.html',
    );
  });
});

describe('SettingHelp', () => {
  it('puts the id on the summary alone and opens the guide in a new tab', () => {
    render(
      <SettingHelp
        id="field-help"
        text="Where alerts are posted."
        guide="deployment-reliability.md#detection-after-deployment"
        about="Alert webhook URL"
        className="help"
      />,
    );

    expect(document.getElementById('field-help')).toHaveTextContent(/^Where alerts are posted\.$/);
    const link = screen.getByRole('link', {
      name: 'Learn more about Alert webhook URL (opens in a new tab)',
    });
    expect(link).toHaveTextContent(/^Learn more/);
    expect(link).toHaveAttribute(
      'href',
      'https://doc.agent.hybridinference.org/deployment-reliability.html#detection-after-deployment',
    );
    expect(link).toHaveAttribute('target', '_blank');
    expect(link).toHaveAttribute('rel', 'noopener noreferrer');
  });

  it('shows the link alone without a summary, and nothing without either', () => {
    const { container, rerender } = render(
      <SettingHelp id="field-help" text="" guide="pgadmin.md" about="pgAdmin" className="help" />,
    );
    expect(document.getElementById('field-help')).toBeNull();
    expect(screen.getByRole('link', { name: /^Learn more about pgAdmin/ })).toBeVisible();

    rerender(<SettingHelp id="field-help" text="" about="pgAdmin" className="help" />);
    expect(container).toBeEmptyDOMElement();
  });
});
