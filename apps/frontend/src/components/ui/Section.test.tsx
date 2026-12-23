// @vitest-environment jsdom
import '@testing-library/jest-dom/vitest';

import { cleanup, render, screen, within } from '@testing-library/react';
import { afterEach, describe, expect, it } from 'vitest';

import { Section } from './Section';

afterEach(cleanup);

describe('a section', () => {
  it('is a region named by its heading, which takes the id a link lands on', () => {
    render(
      <Section
        id="keys"
        title="SSH keys"
        description="Used to sign in."
        actions={<button type="button">Add key</button>}
      >
        <p>None yet.</p>
      </Section>,
    );
    const region = screen.getByRole('region', { name: 'SSH keys' });
    expect(within(region).getByRole('heading', { level: 2 })).toHaveAttribute('id', 'keys');
    expect(region).toHaveTextContent(/^SSH keysAdd keyUsed to sign in\.None yet\.$/);
  });

  it('takes its own name over its heading, one level down in a panel', () => {
    render(
      <Section level={3} title="Setup" label="Setup needs attention">
        Setup stopped.
      </Section>,
    );
    const region = screen.getByRole('region', { name: 'Setup needs attention' });
    expect(within(region).getByRole('heading', { level: 3, name: 'Setup' })).toBeVisible();
  });

  it('draws a hairline under its heading, unless its content has lines of its own', () => {
    const { container, rerender } = render(<Section title="Mail">Queue</Section>);
    expect(container.querySelector('.border-b')).toHaveTextContent('Mail');
    rerender(
      <Section title="Mail" ruled={false}>
        Queue
      </Section>,
    );
    expect(container.querySelector('.border-b')).toBeNull();
  });

  it('is no region without a name', () => {
    render(<Section>Loading…</Section>);
    expect(screen.queryByRole('region')).not.toBeInTheDocument();
    expect(screen.queryByRole('heading')).not.toBeInTheDocument();
  });
});
