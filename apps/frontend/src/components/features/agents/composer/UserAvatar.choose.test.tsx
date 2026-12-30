// @vitest-environment jsdom
import '@testing-library/jest-dom/vitest';
import { act, cleanup, fireEvent, render, screen, waitFor, within } from '@testing-library/react';
import toast from 'react-hot-toast';
import { afterEach, beforeEach, describe, expect, it, vi } from 'vitest';
import { LocaleProvider } from '@/components/providers/LocaleProvider';
import { clearAccountResources } from '@/components/features/profile/accountResource';
import { getInsights, type WorkInsights } from '@/lib/api/insights';
import {
  chooseCompanion,
  getCompanions,
  type Companion,
  type CompanionName,
} from '@/lib/api/companions';
import { getUserProfile, type UserProfile } from '@/lib/api/userProfile';
import { COMPANION_LINE } from './AvatarTile';
import { UserAvatar } from './UserAvatar';
import { useUserHomeProfile } from './useUserHomeProfile';

vi.mock('@/components/providers/AuthProvider', () => ({
  useAuth: () => ({ state: { user: { id: 'alice' } } }),
  useSignedInAccount: () => 'alice',
}));
vi.mock('@/lib/api/insights', () => ({ getInsights: vi.fn() }));
vi.mock('@/lib/api/userProfile', () => ({ getUserProfile: vi.fn() }));
vi.mock('@/lib/api/companions', () => ({
  getCompanions: vi.fn(),
  chooseCompanion: vi.fn(),
}));
vi.mock('react-hot-toast', () => ({ default: { error: vi.fn() } }));

const NAMES: CompanionName[] = [
  'pikachu',
  'bulbasaur',
  'charmander',
  'squirtle',
  'eevee',
  'gengar',
  'jigglypuff',
];
const plain = (name: string) => `data:image/svg+xml,<svg id="${name}"></svg>`;
const inHabitat = (name: string) => `data:image/svg+xml,<svg id="${name}-at-work"></svg>`;
const answer = (companion: CompanionName): Companion => ({
  companion,
  companion_chosen: true,
  companion_data_url: plain(companion),
});
const profile: UserProfile = {
  ...answer('pikachu'),
  companion_chosen: false,
  email: 'alice@example.com',
  first_name: '',
  last_name: '',
  image_data_url: null,
  revision: 0,
};
const insights = (species: CompanionName): WorkInsights => ({
  avatar: { data_url: inHabitat(species), species, style: 'illustrated' },
  suggestions: [],
});

function Home({ firstVisit }: { firstVisit: boolean }) {
  const { view, error } = useUserHomeProfile('alice');
  return <UserAvatar view={view} failed={error} firstVisit={firstVisit} />;
}

async function home(firstVisit = true) {
  render(
    <LocaleProvider>
      <Home firstVisit={firstVisit} />
    </LocaleProvider>,
  );
  const button = await screen.findByRole('button', { name: /your Pokémon/i });
  await waitFor(() => expect(button).toBeEnabled());
  return button;
}

const shown = () => screen.getByRole('button', { name: /your Pokémon/i }).querySelector('img');
async function shelf() {
  const dialog = await screen.findByRole('dialog', { name: 'Choose your Pokémon' });
  await waitFor(() => expect(dialog.querySelectorAll('img')).toHaveLength(7));
  return dialog;
}

beforeEach(() => {
  vi.resetAllMocks();
  clearAccountResources();
  vi.mocked(getInsights).mockResolvedValue(insights('pikachu'));
  vi.mocked(getUserProfile).mockResolvedValue(profile);
  vi.mocked(getCompanions).mockResolvedValue({
    companions: NAMES.map((companion) => ({ companion, data_url: plain(companion) })),
  });
  vi.mocked(chooseCompanion).mockImplementation(async (name) => answer(name));
});
afterEach(cleanup);

describe('choosing a companion', () => {
  it('is offered in words on a first visit alone, and can be done at any time', async () => {
    expect(await home()).toHaveTextContent('Choose your Pokémon');
    cleanup();
    const button = await home(false);
    expect(button).toHaveTextContent('');
    expect(button).toHaveAccessibleName('Choose your Pokémon');
  });

  it('has room under the picture before the words come, so that the task box stays', async () => {
    let read!: (profile: UserProfile) => void;
    vi.mocked(getUserProfile).mockReturnValueOnce(new Promise((done) => (read = done)));
    const { container } = render(
      <LocaleProvider>
        <Home firstVisit />
      </LocaleProvider>,
    );
    const lines = () =>
      Array.from(container.querySelectorAll('span'), (span) => span.className).filter((name) =>
        name.includes(COMPANION_LINE),
      );
    expect(lines()).toHaveLength(1);
    expect(screen.queryByRole('button')).not.toBeInTheDocument();
    await act(async () => read(profile));
    expect(await screen.findByRole('button')).toHaveTextContent('Choose your Pokémon');
    expect(lines()).toHaveLength(1);
  });

  it('shows the pick at once, closes, and names it where the offer was', async () => {
    let save!: (saved: Companion) => void;
    vi.mocked(chooseCompanion).mockReturnValueOnce(new Promise((done) => (save = done)));
    const button = await home();
    fireEvent.click(button);
    const dialog = await shelf();
    expect(within(dialog).getAllByRole('radio')).toHaveLength(7);
    expect(within(dialog).getByRole('radio', { name: 'Pikachu' })).toBeChecked();

    vi.mocked(getInsights).mockResolvedValue(insights('eevee'));
    fireEvent.click(within(dialog).getByRole('radio', { name: 'Eevee' }));
    expect(screen.queryByRole('dialog')).not.toBeInTheDocument();
    expect(button).toHaveFocus();
    expect(shown()).toHaveAttribute('src', plain('eevee'));
    expect(button).toHaveTextContent('Eevee');
    expect(button).toHaveAccessibleName('Eevee, change your Pokémon');
    // The habitat of the reader's work comes back once it is saved.
    await act(async () => save(answer('eevee')));
    await waitFor(() => expect(shown()).toHaveAttribute('src', inHabitat('eevee')));
  });

  it('keeps the one the account has when that is the one picked', async () => {
    const button = await home();
    fireEvent.click(button);
    fireEvent.click(within(await shelf()).getByRole('radio', { name: 'Pikachu' }));
    await waitFor(() => expect(chooseCompanion).toHaveBeenCalledWith('pikachu'));
    expect(button).toHaveTextContent('Pikachu');
  });

  it('moves with the arrow keys without choosing, and chooses with Enter', async () => {
    fireEvent.click(await home());
    const dialog = await shelf();
    const [pikachu, bulbasaur] = within(dialog).getAllByRole('radio');
    pikachu.focus();
    fireEvent.keyDown(pikachu, { key: 'ArrowRight' });
    expect(bulbasaur).toHaveFocus();
    expect(chooseCompanion).not.toHaveBeenCalled();
    fireEvent.keyDown(bulbasaur, { key: 'Enter' });
    await waitFor(() => expect(chooseCompanion).toHaveBeenCalledWith('bulbasaur'));
  });

  it('brings back the saved one and says so when a pick is not saved', async () => {
    vi.mocked(chooseCompanion).mockRejectedValueOnce(new Error('Offline'));
    const button = await home();
    fireEvent.click(button);
    fireEvent.click(within(await shelf()).getByRole('radio', { name: 'Gengar' }));
    await waitFor(() =>
      expect(toast.error).toHaveBeenCalledWith('Your Pokémon was not saved. Try again.'),
    );
    expect(shown()).toHaveAttribute('src', inHabitat('pikachu'));
    expect(button).toHaveTextContent('Choose your Pokémon');
  });

  it('ends with the last of several quick picks', async () => {
    let first!: (saved: Companion) => void;
    vi.mocked(chooseCompanion).mockReturnValueOnce(new Promise((done) => (first = done)));
    const button = await home();
    for (const name of ['Eevee', 'Squirtle', 'Gengar']) {
      fireEvent.click(button);
      fireEvent.click(within(await shelf()).getByRole('radio', { name }));
    }
    await act(async () => first(answer('eevee')));
    await waitFor(() => expect(chooseCompanion).toHaveBeenCalledTimes(2));
    expect(vi.mocked(chooseCompanion).mock.calls.flat()).toEqual(['eevee', 'gengar']);
    expect(button).toHaveTextContent('Gengar');
  });

  it('sends the later pick when an earlier one fails', async () => {
    let fail!: (error: Error) => void;
    vi.mocked(chooseCompanion).mockReturnValueOnce(new Promise((_, no) => (fail = no)));
    const button = await home();
    for (const name of ['Eevee', 'Gengar']) {
      fireEvent.click(button);
      fireEvent.click(within(await shelf()).getByRole('radio', { name }));
    }
    await act(async () => fail(new Error('Offline')));
    await waitFor(() => expect(chooseCompanion).toHaveBeenLastCalledWith('gengar'));
    expect(button).toHaveTextContent('Gengar');
    expect(toast.error).not.toHaveBeenCalled();
  });

  it('sends a pick made after signing in again, whatever the last sign-in still waits for', async () => {
    vi.mocked(chooseCompanion).mockReturnValueOnce(new Promise(() => {}));
    fireEvent.click(await home());
    fireEvent.click(within(await shelf()).getByRole('radio', { name: 'Eevee' }));
    cleanup();
    clearAccountResources();
    fireEvent.click(await home());
    fireEvent.click(within(await shelf()).getByRole('radio', { name: 'Gengar' }));
    await waitFor(() => expect(chooseCompanion).toHaveBeenLastCalledWith('gengar'));
  });

  it('shows a pick while the habitat is still being read', async () => {
    vi.mocked(getInsights).mockReturnValue(new Promise(() => {}));
    fireEvent.click(await home());
    fireEvent.click(within(await shelf()).getByRole('radio', { name: 'Eevee' }));
    expect(shown()).toHaveAttribute('src', plain('eevee'));
  });

  it('offers to try again when the pictures cannot be read', async () => {
    vi.mocked(getCompanions).mockRejectedValue(new Error('Offline'));
    fireEvent.click(await home());
    const dialog = await screen.findByRole('dialog');
    await within(dialog).findByText('The Pokémon could not be loaded.');
    const again = within(dialog).getByRole('button', { name: /again|retry/i });
    expect(again).toHaveFocus();
    vi.mocked(getCompanions).mockResolvedValue({
      companions: NAMES.map((companion) => ({ companion, data_url: plain(companion) })),
    });
    fireEvent.click(again);
    expect(within(await shelf()).getAllByRole('radio')).toHaveLength(7);
    expect(within(dialog).getByRole('radio', { name: 'Pikachu' })).toHaveFocus();
  });

  it('is not offered on a photo, which is the avatar then', async () => {
    vi.mocked(getUserProfile).mockResolvedValue({
      ...profile,
      image_data_url: 'data:image/png;base64,cGhvdG8=',
    });
    render(
      <LocaleProvider>
        <Home firstVisit />
      </LocaleProvider>,
    );
    expect(await screen.findByRole('img', { name: 'Your profile image' })).toBeInTheDocument();
    expect(screen.queryByRole('button')).not.toBeInTheDocument();
  });
});
