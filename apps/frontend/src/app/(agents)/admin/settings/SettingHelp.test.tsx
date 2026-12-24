// @vitest-environment jsdom
import '@testing-library/jest-dom/vitest';

import { cleanup, fireEvent, render, screen, within } from '@testing-library/react';
import { afterEach, describe, expect, it } from 'vitest';

import { SettingAbout, guideUrl } from './SettingHelp';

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

describe('SettingAbout', () => {
  const guide = 'deployment-reliability.md#detection-after-deployment';

  it('opens the explanation with the guide, which leads to a new tab', () => {
    render(<SettingAbout name="Alert webhook URL" text="Where alerts are posted." guide={guide} />);
    expect(screen.queryByText('Where alerts are posted.')).toBeNull();

    fireEvent.click(screen.getByRole('button', { name: 'About Alert webhook URL' }));
    const about = screen.getByRole('dialog', { name: 'About Alert webhook URL' });
    expect(about).toHaveTextContent('Where alerts are posted.');
    const link = within(about).getByRole('link', {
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

  it('holds the link alone without an explanation, and is not there without either', () => {
    const { container, rerender } = render(
      <SettingAbout name="pgAdmin" text="" guide="pgadmin.md" />,
    );
    fireEvent.click(screen.getByRole('button', { name: 'About pgAdmin' }));
    expect(
      within(screen.getByRole('dialog')).getByRole('link', { name: /^Learn more about pgAdmin/ }),
    ).toBeVisible();

    rerender(<SettingAbout name="pgAdmin" text="" />);
    expect(container).toBeEmptyDOMElement();
  });
});
