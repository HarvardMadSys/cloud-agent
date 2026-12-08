// @vitest-environment jsdom
import '@testing-library/jest-dom/vitest';

import { cleanup, fireEvent, render, screen, waitFor } from '@testing-library/react';
import { afterEach, beforeEach, describe, expect, it, vi } from 'vitest';

import type { ModelConnectionList, ModelSignInOffer } from '@/lib/api/modelConnections';

import { ModelSignInCard } from './ModelSignInButton';

const api = vi.hoisted(() => ({ start: vi.fn(), create: vi.fn() }));

vi.mock('@/lib/api/modelConnections', () => ({
  startModelSignIn: api.start,
  createModelAccount: api.create,
}));
vi.mock('../agents/githubAccess', () => ({ leaveFor: vi.fn() }));

beforeEach(() => {
  api.start.mockReset();
  api.create.mockReset();
});

afterEach(cleanup);

function list(offer: ModelSignInOffer | null): ModelConnectionList {
  return { configured: true, enabled: true, sign_in: offer } as unknown as ModelConnectionList;
}

const oneClick: ModelSignInOffer = {
  name: 'Example Inference',
  base_url: 'https://api.provider.example/v1',
  creates_account: true,
};

describe('ModelSignInCard', () => {
  it('offers one click, without naming the provider, where it makes the account', async () => {
    api.create.mockResolvedValue({ connection: {}, skipped_models: [] });
    const onChanged = vi.fn();
    const { container } = render(
      <ModelSignInCard list={list(oneClick)} editing={false} onChanged={onChanged} />,
    );
    expect(container).toHaveTextContent('Get models to run your agents with, in one click.');
    expect(container).not.toHaveTextContent('Example Inference');

    fireEvent.click(screen.getByRole('button', { name: 'Set up models' }));

    await waitFor(() => expect(onChanged).toHaveBeenCalledTimes(1));
    expect(api.create).toHaveBeenCalledTimes(1);
    expect(api.start).not.toHaveBeenCalled();
  });

  it('reads the list again after a failure too, which may have saved', async () => {
    api.create.mockRejectedValue(new Error('Verifying your models took too long.'));
    const onChanged = vi.fn();
    render(<ModelSignInCard list={list(oneClick)} editing={false} onChanged={onChanged} />);

    fireEvent.click(screen.getByRole('button', { name: 'Set up models' }));

    expect(await screen.findByRole('alert')).toHaveTextContent(
      'Verifying your models took too long.',
    );
    expect(onChanged).toHaveBeenCalledTimes(1);
  });

  it('keeps the trip where the provider does not make the account', () => {
    const { container } = render(
      <ModelSignInCard
        list={list({ name: 'Example Inference', base_url: 'https://api.provider.example/v1' })}
        editing={false}
      />,
    );
    expect(container).toHaveTextContent('Sign up at Example Inference');
    expect(
      screen.getByRole('button', { name: 'Create or link a Example Inference account' }),
    ).toBeInTheDocument();
  });

  it('offers nothing while a connection is being edited', () => {
    const { container } = render(<ModelSignInCard list={list(oneClick)} editing />);
    expect(container).toBeEmptyDOMElement();
  });
});
