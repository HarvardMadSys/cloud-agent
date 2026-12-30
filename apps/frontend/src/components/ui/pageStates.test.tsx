// @vitest-environment jsdom
import '@testing-library/jest-dom/vitest';
import { cleanup, render, screen } from '@testing-library/react';
import { afterEach, describe, expect, it } from 'vitest';

import { Bone } from './Bone';
import { Callout } from './Callout';
import { EmptyState } from './EmptyState';
import { LoadingLine } from './LoadingLine';

afterEach(cleanup);

describe('LoadingLine', () => {
  it('is a status, with the size and margins of the line it stands for', () => {
    render(<LoadingLine className="mt-4 text-xs">Loading turns…</LoadingLine>);
    const line = screen.getByRole('status');
    expect(line).toHaveTextContent('Loading turns…');
    expect(line).toHaveClass('mt-4', 'text-xs', 'text-muted');
    expect(line).not.toHaveClass('text-sm');
  });
});

describe('EmptyState', () => {
  it('is quiet text with no role of its own', () => {
    render(<EmptyState title="Collection is off">No samples yet.</EmptyState>);
    const line = screen.getByText('No samples yet.');
    expect(line).toHaveClass('text-sm', 'text-secondary');
    expect(line).toHaveAttribute('title', 'Collection is off');
    expect(line).not.toHaveAttribute('role');
  });
});

describe('Callout', () => {
  it('has only the role its caller gives', () => {
    const { rerender } = render(<Callout>Shared with the team.</Callout>);
    expect(screen.queryByRole('alert')).not.toBeInTheDocument();
    rerender(<Callout role="alert">Shared with the team.</Callout>);
    expect(screen.getByRole('alert')).toHaveTextContent('Shared with the team.');
  });

  it('takes its tint from the tone and the element it is asked for', () => {
    render(
      <Callout as="p" tone="error" role="note">
        Setup failed.
      </Callout>,
    );
    const note = screen.getByRole('note');
    expect(note.tagName).toBe('P');
    expect(note).toHaveClass('border-status-error/30', 'bg-status-error-tint', 'text-foreground');
  });
});

describe('Bone', () => {
  it('is a block of the size given, and still where motion is reduced', () => {
    const { container } = render(<Bone aria-hidden className="h-3 w-24" />);
    const bone = container.firstElementChild!;
    expect(bone).toHaveClass('block', 'h-3', 'w-24', 'motion-safe:animate-pulse');
    expect(bone).not.toHaveClass('animate-pulse');
    expect(bone).toHaveAttribute('aria-hidden', 'true');
  });
});
