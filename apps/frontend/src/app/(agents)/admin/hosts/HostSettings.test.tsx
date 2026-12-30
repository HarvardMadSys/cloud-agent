// @vitest-environment jsdom
import '@testing-library/jest-dom/vitest';

import { cleanup, render, screen } from '@testing-library/react';
import { afterEach, describe, expect, it } from 'vitest';

import { ServerDefaultsNote } from './HostSettings';

afterEach(cleanup);

describe('ServerDefaultsNote', () => {
  it('links to each place whose values every server shares', () => {
    render(<ServerDefaultsNote />);
    for (const [name, href] of [
      ['sandbox defaults', '/admin/settings/sandboxes'],
      ['agent versions', '/admin/agents'],
      ['compute setup', '/admin/settings/servers'],
    ]) {
      expect(screen.getByRole('link', { name })).toHaveAttribute('href', href);
    }
  });
});
