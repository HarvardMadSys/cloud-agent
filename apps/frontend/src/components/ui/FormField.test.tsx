// @vitest-environment jsdom
import '@testing-library/jest-dom/vitest';

import { cleanup, fireEvent, render, screen } from '@testing-library/react';
import { afterEach, describe, expect, it } from 'vitest';

import { FormField, type FieldLayout } from './FormField';

afterEach(cleanup);

describe('FormField', () => {
  it('names the control by its label alone, and describes it by its hint', () => {
    render(
      <FormField label="Name" mark={<span>Changed</span>} hint="Shown in lists.">
        <input />
      </FormField>,
    );
    const field = screen.getByRole('textbox', { name: 'Name' });
    expect(field).toHaveAccessibleDescription('Shown in lists.');
    expect(field).not.toHaveAttribute('aria-invalid');
    expect(screen.getByText('Changed')).toBeVisible();
  });

  it('keeps what a field is for behind an (i) that is no part of its name', () => {
    render(
      <FormField label="Name" about="Shown in lists.">
        <input />
      </FormField>,
    );
    expect(screen.getByRole('textbox', { name: 'Name' })).not.toHaveAccessibleDescription();
    expect(screen.queryByText('Shown in lists.')).not.toBeInTheDocument();
    fireEvent.click(screen.getByRole('button', { name: 'About Name' }));
    expect(screen.getByRole('dialog', { name: 'About Name' })).toHaveTextContent(
      /^Shown in lists\.$/,
    );
  });

  it('marks the control invalid and describes it by its error, then its hint', () => {
    const { rerender } = render(
      <FormField label="Name" hint="Shown in lists." error="Enter a name.">
        <input />
      </FormField>,
    );
    const field = screen.getByRole('textbox', { name: 'Name' });
    expect(field).toBeInvalid();
    expect(field).toHaveAccessibleDescription('Enter a name. Shown in lists.');
    expect(screen.queryByRole('alert')).not.toBeInTheDocument();

    rerender(
      <FormField label="Name" hint="Shown in lists." error="Enter a name." announceError>
        <input />
      </FormField>,
    );
    expect(screen.getByRole('alert')).toHaveTextContent('Enter a name.');

    rerender(
      <FormField label="Name" hint="Shown in lists." error="">
        <input />
      </FormField>,
    );
    expect(screen.getByRole('textbox', { name: 'Name' })).toBe(field);
    expect(field).toBeValid();
    expect(field).toHaveAccessibleDescription('Shown in lists.');
  });

  it("keeps the control's own id, description and invalid state", () => {
    render(
      <>
        <FormField label="Name" hint="Shown in lists.">
          <input id="team-name" aria-describedby="more" aria-invalid />
        </FormField>
        <p id="more">It can change.</p>
      </>,
    );
    const field = screen.getByLabelText('Name');
    expect(field).toHaveAttribute('id', 'team-name');
    expect(field).toHaveAccessibleDescription('Shown in lists. It can change.');
    expect(field).toBeInvalid();
  });

  it('ties a control among others through the child function', () => {
    render(
      <FormField label="Model" error="Not a model ID.">
        {(control) => (
          <div>
            <input {...control} />
            <button type="button">Add</button>
          </div>
        )}
      </FormField>,
    );
    expect(screen.getByLabelText('Model')).toBeInvalid();
    expect(screen.getByLabelText('Model')).toHaveAccessibleDescription('Not a model ID.');
  });

  it.each<FieldLayout>(['stacked', 'divided', 'row', 'setting', 'inline'])(
    'shows every part in the %s layout',
    (layout) => {
      render(
        <FormField
          layout={layout}
          label="Key"
          action={<button type="button">Help</button>}
          hint="A"
          error="B"
        >
          <input />
        </FormField>,
      );
      expect(screen.getByLabelText('Key')).toHaveAccessibleDescription('B A');
      expect(screen.getByRole('button', { name: 'Help' })).toBeVisible();
    },
  );
});
