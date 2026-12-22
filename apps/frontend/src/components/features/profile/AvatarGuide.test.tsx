// @vitest-environment jsdom
import '@testing-library/jest-dom/vitest';
import { cleanup, fireEvent, render, screen, within } from '@testing-library/react';
import { afterEach, beforeEach, describe, expect, it, vi } from 'vitest';
import { LocaleProvider } from '@/components/providers/LocaleProvider';
import { getUserProfile, type UserProfile } from '@/lib/api/userProfile';
import { LOCALE_STORAGE_KEY } from '@/lib/i18n/locales';
import { ProfileSettings } from '@/components/features/settings/ProfileSettings';
import { AvatarGuide } from './AvatarGuide';

const auth = vi.hoisted(() => ({ user: { id: 'alice' } as { id: string } | null }));
vi.mock('@/components/providers/AuthProvider', () => ({
  useAuth: () => ({ state: { user: auth.user } }),
}));
vi.mock('@/lib/api/userProfile', () => ({ getUserProfile: vi.fn(), saveUserProfile: vi.fn() }));

const profile: UserProfile = {
  email: 'alice@example.com',
  first_name: 'Alice',
  last_name: 'Yang',
  image_data_url: null,
  revision: 3,
  companion_data_url: 'data:image/svg+xml,<svg id="alice-companion"></svg>',
};

beforeEach(() => {
  localStorage.clear();
  localStorage.setItem(LOCALE_STORAGE_KEY, 'en');
  auth.user = { id: 'alice' };
  vi.mocked(getUserProfile).mockResolvedValue(profile);
});
afterEach(cleanup);

describe('how the avatar is generated', () => {
  it('leaves the closed text to the browser, so find in page can open it', () => {
    const { container } = render(
      <LocaleProvider>
        <AvatarGuide />
      </LocaleProvider>,
    );
    const details = container.querySelector('details')!;
    expect(details).not.toHaveAttribute('open');
    expect(details.querySelector('[hidden]')).toBeNull();
    // The browser opens it itself; the page keeps it open, and closes it on a press.
    details.open = true;
    fireEvent(details, new Event('toggle'));
    expect(details).toHaveAttribute('open');
    fireEvent.click(details.querySelector('summary')!);
    expect(details).not.toHaveAttribute('open');
  });

  it('is explained under My Settings › Profile, beside the image it stands in for', async () => {
    render(<ProfileSettings />);

    const section = screen.getByRole('region', { name: 'Profile' });
    await within(section).findByRole('button', { name: 'Upload image' });
    const summary = within(section).getByText('How your avatar is generated');
    expect(summary.tagName).toBe('SUMMARY');
    expect(
      within(section)
        .getByRole('button', { name: 'Upload image' })
        .compareDocumentPosition(summary) & Node.DOCUMENT_POSITION_FOLLOWING,
    ).toBeTruthy();
  });

  it('is not offered to someone signed out, who has no avatar to explain', () => {
    auth.user = null;
    render(<ProfileSettings />);
    expect(screen.queryByText('How your avatar is generated')).not.toBeInTheDocument();
  });

  // The image on Profile is the account's fixed companion. Only New task's avatar has a habitat and
  // badges that follow recent work, so the guide says that first.
  it('says, before the habitat and badges, that New task’s avatar shows them and this page’s does not', () => {
    render(
      <LocaleProvider>
        <AvatarGuide />
      </LocaleProvider>,
    );

    const guide = screen.getByText('How your avatar is generated').closest('details')!;
    const generation = within(guide).getByText(/Pokémon avatar is assembled/);
    expect(generation).toHaveTextContent(
      'On New task, its habitat and work badges come from English keywords',
    );
    expect(generation).toHaveTextContent(
      'On this page, your companion keeps its default habitat, with no badges.',
    );
    for (const later of ['Habitat palette', 'Work orbit', 'Work area colors and badges']) {
      expect(
        generation.compareDocumentPosition(within(guide).getByText(later)) &
          Node.DOCUMENT_POSITION_FOLLOWING,
      ).toBeTruthy();
    }
  });

  it('opens a native guide to the companion, its habitat and all seven work areas', () => {
    render(
      <LocaleProvider>
        <AvatarGuide />
      </LocaleProvider>,
    );

    const summary = screen.getByText('How your avatar is generated');
    const guide = summary.closest('details')!;
    const generation = within(guide).getByText(
      /Pokémon avatar is assembled from layered illustrated shapes/,
    );
    expect(summary.tagName).toBe('SUMMARY');
    expect(guide).not.toHaveAttribute('open');
    expect(generation).not.toBeVisible();

    fireEvent.click(summary);
    expect(guide).toHaveAttribute('open');
    expect(generation).toBeVisible();
    expect(generation).toHaveTextContent(
      'English keywords in up to your 50 most recent eligible requests across projects.',
    );
    expect(within(guide).getByText(/uploaded profile image is your avatar/)).toHaveTextContent(
      'When you have no uploaded image, your Pokémon companion is used instead.',
    );
    expect(within(guide).getByText('Your Pokémon companion')).toBeVisible();
    expect(
      within(guide).getByText(
        /Pikachu, Bulbasaur, Charmander, Squirtle, Eevee, Gengar, or Jigglypuff/,
      ),
    ).toHaveTextContent(
      'Silhouette, ears, tail, and face are layered together; familiar Pokémon colors stay the same.',
    );
    expect(within(guide).getByText('Habitat palette')).toBeVisible();
    expect(within(guide).getByText(/backdrop, halo, and platform take their colors/)).toBeVisible();
    expect(within(guide).getByText('Work orbit')).toBeVisible();
    expect(within(guide).getByText(/The largest badge at the top right/)).toHaveTextContent(
      'They describe topics, not skill levels or achievements.',
    );
    expect(within(guide).getByText(/The largest badge at the top right/)).toHaveTextContent(
      'the left badge shows the second. Smaller badges below show the rest of your recent mix.',
    );
    expect(
      within(guide).getByText(/account-specific default habitat with decorative details/),
    ).toBeVisible();
    expect(
      within(guide).getByText(/worked out from your latest requests each time you open New task/),
    ).toHaveTextContent(
      'Nothing is stored, and memory settings do not affect them; your companion, pose, and expression never change.',
    );

    const legend = within(guide).getByRole('list');
    expect(
      within(legend)
        .getAllByRole('listitem')
        .map((item) => item.textContent),
    ).toEqual([
      'Code brackets · Blue · Backend and APIs',
      'Window · Rose · Frontend and UI',
      'Checkmark · Green · Testing',
      'Bug · Gold · Reliability and debugging',
      'Shield · Violet · Security',
      'Database · Teal · Data and storage',
      'Cloud · Peach · Deployment and infrastructure',
    ]);
    expect(legend).toBeVisible();

    fireEvent.click(summary);
    expect(guide).not.toHaveAttribute('open');
    expect(generation).not.toBeVisible();
  });
});
