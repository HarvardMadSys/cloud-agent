// @vitest-environment jsdom
import '@testing-library/jest-dom/vitest';

import { cleanup, fireEvent, render, screen } from '@testing-library/react';
import { afterEach, describe, expect, it, vi } from 'vitest';

import { AdminNoticePlace, AtFoot, ConsoleNotice } from './AdminNoticePlace';

afterEach(() => {
  cleanup();
  vi.restoreAllMocks();
});

const notice = (
  <AtFoot>
    <ConsoleNotice
      tone="alarm"
      lead="Turns are not starting."
      text="The queue could not be read."
      href="/admin/servers"
      action="Open Servers"
    />
  </AtFoot>
);

describe("a console page's notice", () => {
  it('stands at the foot of the page, wherever the page puts it', () => {
    render(
      <AdminNoticePlace>
        {notice}
        <p>The last line of the page</p>
      </AdminNoticePlace>,
    );
    const last = screen.getByText('The last line of the page');
    const alert = screen.getByRole('alert');
    expect(last.compareDocumentPosition(alert) & Node.DOCUMENT_POSITION_FOLLOWING).toBeTruthy();
    expect(alert).toHaveTextContent('Turns are not starting. The queue could not be read.');
  });

  it('is drawn where it stands outside the console layout', () => {
    render(notice);
    expect(screen.getByRole('alert')).toBeInTheDocument();
  });

  it('offers More only when its line is cut, and never cuts the link', () => {
    const view = render(notice);
    expect(screen.queryByRole('button', { name: 'More' })).not.toBeInTheDocument();
    view.unmount();

    vi.spyOn(Element.prototype, 'scrollWidth', 'get').mockReturnValue(900);
    vi.spyOn(Element.prototype, 'clientWidth', 'get').mockReturnValue(600);
    render(notice);
    const text = screen.getByText(/The queue could not be read/);
    expect(text).toHaveClass('truncate');
    expect(text).not.toContainElement(screen.getByRole('link', { name: 'Open Servers' }));
    const more = screen.getByRole('button', { name: 'More' });
    expect(more).toHaveAttribute('aria-expanded', 'false');
    fireEvent.click(more);
    expect(text).not.toHaveClass('truncate');
    fireEvent.click(screen.getByRole('button', { name: 'Less' }));
    expect(text).toHaveClass('truncate');
  });
});
