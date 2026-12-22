// @vitest-environment jsdom
import '@testing-library/jest-dom/vitest';

import { cleanup, render, screen } from '@testing-library/react';
import { afterEach, describe, expect, it } from 'vitest';

import { FieldRow } from './settingRows';

afterEach(cleanup);

describe('FieldRow', () => {
  it('says a field is changed and what it was, without renaming the field', () => {
    const { rerender } = render(
      <FieldRow label="Template name" hint="Name of the profile.">
        <input aria-label="Template name" defaultValue="node" />
      </FieldRow>,
    );
    expect(screen.queryByText('Changed')).not.toBeInTheDocument();
    expect(screen.getByText('Name of the profile.')).toBeInTheDocument();

    rerender(
      <FieldRow label="Template name" hint="Name of the profile." was="node">
        <input aria-label="Template name" defaultValue="node-2" />
      </FieldRow>,
    );
    expect(screen.getByText('Changed')).toBeInTheDocument();
    expect(screen.getByText('Was node.')).toBeInTheDocument();
    // The field keeps its own name; the row's text focuses it.
    const field = screen.getByRole('textbox', { name: 'Template name' });
    expect(field.closest('label')).toHaveTextContent('Template name');
  });
});
