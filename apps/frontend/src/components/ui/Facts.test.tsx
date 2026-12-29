// @vitest-environment jsdom
import '@testing-library/jest-dom/vitest';

import { cleanup, render, screen } from '@testing-library/react';
import { afterEach, describe, expect, it } from 'vitest';

import { Fact, Facts } from './Facts';

afterEach(cleanup);

describe('facts', () => {
  it.each(['rows', 'columns', 'plain', 'small', 'tiles', 'drawer'] as const)(
    'are a list of labels and values set as %s',
    (look) => {
      const { container } = render(
        <Facts label="Sandbox facts" look={look}>
          <Fact label="Server" tip="Where it runs.">
            node-1
          </Fact>
          <Fact label="Error" tone="error">
            Lost
          </Fact>
        </Facts>,
      );
      expect(container.querySelector('dl')).toHaveAccessibleName('Sandbox facts');
      expect(screen.getAllByRole('term').map((term) => term.textContent)).toEqual([
        'Server',
        'Error',
      ]);
      expect(screen.getAllByRole('definition').map((value) => value.textContent)).toEqual([
        'node-1',
        'Lost',
      ]);
      expect(screen.getByText('Server')).toHaveAttribute('title', 'Where it runs.');
      expect(screen.getByText('Lost')).toHaveClass('text-status-error');
    },
  );

  it('sets them one after another in a line, each with one tip over label and value', () => {
    render(
      <Facts look="inline" className="flex-col">
        <Fact label="Blocked by" tip="To-dos to finish first." tone="warning">
          #1, #2
        </Fact>
      </Facts>,
    );
    expect(screen.getByRole('term')).toHaveTextContent('Blocked by');
    const value = screen.getByRole('definition');
    expect(value).toHaveTextContent('#1, #2');
    expect(value).toHaveClass('text-status-warning');
    expect(value.closest('[title]')).toHaveAttribute('title', 'To-dos to finish first.');
    expect(value.closest('[title]')).toContainElement(screen.getByRole('term'));
  });

  it('sets a figure at the far end, and reads what it covers after it', () => {
    render(
      <Facts>
        <Fact label="Peak memory" figure detail="One process, not all of them.">
          1.2 GiB
        </Fact>
      </Facts>,
    );
    const value = screen.getByText('1.2 GiB');
    expect(value).toHaveClass('text-right', 'tabular-nums');
    expect(value).toHaveAttribute('title', 'One process, not all of them.');
    expect(value).toHaveAttribute('aria-label', '1.2 GiB. One process, not all of them.');
  });
});
