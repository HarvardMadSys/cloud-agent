// @vitest-environment jsdom

import { cleanup, render } from '@testing-library/react';
import { afterEach, describe, expect, it } from 'vitest';
import { AfterLoadingDialog, LoadingDialogExit } from './dialogMotion';

function Loading() {
  return (
    <div data-testid="loading" className="ui-scrim">
      <div className="ui-dialog-panel" />
      <LoadingDialogExit />
    </div>
  );
}

function Dialog() {
  return (
    <div data-testid="dialog">
      <div data-testid="scrim" className="ui-scrim" />
      <div data-testid="panel" className="ui-dialog-panel" />
      <AfterLoadingDialog />
    </div>
  );
}

afterEach(cleanup);

describe('a dialog taking over from its loading dialog', () => {
  it('skips the entrance of its scrim and panel', () => {
    const view = render(<Loading />);
    view.rerender(<Dialog />);
    expect(view.getByTestId('scrim').style.animation).toBe('none');
    expect(view.getByTestId('panel').style.animation).toBe('none');
  });

  it('plays its entrance when it opens by itself', () => {
    const view = render(<Dialog />);
    expect(view.getByTestId('scrim').style.animation).toBe('');
    expect(view.getByTestId('panel').style.animation).toBe('');
  });

  it('plays its entrance when it opens after a loading dialog was closed', async () => {
    const view = render(<Loading />);
    view.rerender(<span />);
    await Promise.resolve();
    view.rerender(<Dialog />);
    expect(view.getByTestId('scrim').style.animation).toBe('');
  });
});
