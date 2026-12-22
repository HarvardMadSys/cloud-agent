// @vitest-environment jsdom
import { useEffect } from 'react';
import { act, cleanup, render, screen } from '@testing-library/react';
import { afterEach, describe, expect, it, vi } from 'vitest';
import { onDemand, useLoadWhen } from './onDemand';

afterEach(cleanup);

const mounted = vi.fn();
function Dialog({ title }: { title: string }) {
  useEffect(() => {
    mounted();
  }, []);
  return <p>{title}</p>;
}

function deferred() {
  let resolve!: () => void;
  let reject!: (cause: Error) => void;
  const importer = vi.fn(
    () =>
      new Promise<typeof Dialog>((done, fail) => {
        resolve = () => done(Dialog);
        reject = fail;
      }),
  );
  const OnDemand = onDemand<{ title: string }>(importer, ({ title }) => <p>Loading {title}</p>);
  return {
    OnDemand,
    importer,
    arrive: () => act(async () => resolve()),
    fail: () => act(async () => reject(new Error('offline'))),
  };
}

describe('onDemand', () => {
  it('renders at once when its code was loaded ahead', async () => {
    const { OnDemand, importer, arrive } = deferred();
    const loading = OnDemand.load();
    await arrive();
    await loading;
    render(<OnDemand title="Environment" />);
    expect(screen.getByText('Environment')).toBeTruthy();
    expect(importer).toHaveBeenCalledTimes(1);
  });

  it('shows the fallback until the code arrives', async () => {
    const { OnDemand, arrive } = deferred();
    render(<OnDemand title="Environment" />);
    expect(screen.getByText('Loading Environment')).toBeTruthy();
    await arrive();
    expect(await screen.findByText('Environment')).toBeTruthy();
  });

  it('keeps what is open when a later load finishes', async () => {
    mounted.mockClear();
    const { OnDemand, arrive } = deferred();
    const view = render(<OnDemand title="Environment" />);
    await arrive();
    await screen.findByText('Environment');
    const loading = OnDemand.load();
    await arrive();
    await loading;
    view.rerender(<OnDemand title="Another" />);
    expect(screen.getByText('Another')).toBeTruthy();
    expect(mounted).toHaveBeenCalledTimes(1);
  });
});

describe('useLoadWhen', () => {
  it('loads once the part can be opened, and again on opening after a failure', async () => {
    const { OnDemand, importer, arrive, fail } = deferred();
    function Opener({ reachable, open }: { reachable: boolean; open: boolean }) {
      useLoadWhen(reachable, OnDemand);
      return open ? <OnDemand title="Environment" /> : null;
    }
    const view = render(<Opener reachable={false} open={false} />);
    expect(importer).not.toHaveBeenCalled();
    view.rerender(<Opener reachable open={false} />);
    expect(importer).toHaveBeenCalledTimes(1);
    await fail();
    view.rerender(<Opener reachable open />);
    expect(importer).toHaveBeenCalledTimes(2);
    await arrive();
    expect(await screen.findByText('Environment')).toBeTruthy();
  });
});
