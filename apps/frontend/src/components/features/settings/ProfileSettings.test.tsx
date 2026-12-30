// @vitest-environment jsdom
import '@testing-library/jest-dom/vitest';
import {
  act,
  cleanup,
  fireEvent,
  render,
  renderHook,
  screen,
  waitFor,
} from '@testing-library/react';
import { afterEach, beforeEach, describe, expect, it, vi } from 'vitest';
import { APIError } from '@/lib/utils/errors';
import { getUserProfile, saveUserProfile, type UserProfile } from '@/lib/api/userProfile';
import { useUserProfile } from '@/components/features/profile/useUserProfile';
import { expectReady } from '@/test/heldRequest';
import { deferred } from '@/test/deferred';
import { ProfileSettings } from './ProfileSettings';

const auth = vi.hoisted(() => ({
  user: { id: 'alice' } as { id: string; identity?: { user_name: string | null } } | null,
}));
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
  companion: 'pikachu',
  companion_chosen: false,
  companion_data_url: 'data:image/svg+xml,<svg id="alice-companion"></svg>',
};
const companion = { dataUrl: profile.companion_data_url };

/** Each format's first bytes, as the server's image library knows them. */
const PNG = '\x89PNG\r\n\x1a\n';
const JPEG = '\xff\xd8\xff\xe0';
const WEBP = 'RIFF\x24\x00\x00\x00WEBPVP8 ';
function bytes(...parts: string[]) {
  return Uint8Array.from(parts.join(''), (char) => char.charCodeAt(0));
}
const READ_ERROR =
  'Could not use this image. Choose a valid PNG, JPEG, or WebP with at most 16 million pixels.';
const SAVE_ERROR = 'Could not save your profile. Your edits are kept. Please try again.';
/** What the API client makes of the 422 by which the server refuses the picture. */
const pictureRefused = () =>
  new APIError('invalid_profile_image', 'The image format does not match its file type.', 422);
const nameRefused = () =>
  new APIError('UNKNOWN_ERROR', 'Check the profile fields and image size.', 422);

/**
 * jsdom loads no image, so each data URL decodes as its bytes say, whatever
 * type it declares, as a browser's does: a payload that says "not an image"
 * fails, and one that says "huge" decodes above the pixel bound.
 */
class DecodingImage {
  onload: (() => void) | null = null;
  onerror: (() => void) | null = null;
  naturalWidth = 0;
  naturalHeight = 0;
  set src(url: string) {
    const bytes = atob(url.slice(url.indexOf(',') + 1));
    setTimeout(() => {
      if (bytes.includes('not an image')) return this.onerror?.();
      [this.naturalWidth, this.naturalHeight] = bytes.includes('huge') ? [5000, 4000] : [64, 64];
      this.onload?.();
    });
  }
}

beforeEach(() => {
  vi.stubGlobal('Image', DecodingImage);
  auth.user = { id: 'alice' };
  vi.mocked(getUserProfile).mockResolvedValue(profile);
  vi.mocked(saveUserProfile).mockImplementation(async (value) => ({
    ...profile,
    ...value,
    revision: 4,
  }));
});
afterEach(() => {
  cleanup();
  vi.resetAllMocks();
  vi.unstubAllGlobals();
});

async function openProfile() {
  const view = render(<ProfileSettings />);
  await screen.findByDisplayValue('Alice');
  return view;
}

describe('Profile settings', () => {
  it('opens with the profile the app has, ready to edit, and takes what changed since', async () => {
    (await openProfile()).unmount();
    const read = deferred<UserProfile>();
    vi.mocked(getUserProfile).mockReturnValueOnce(read.promise);
    render(<ProfileSettings />);
    expect(screen.getByLabelText('First name')).toHaveValue('Alice');
    expect(screen.getByLabelText('First name')).toBeEnabled();
    expect(screen.getByText('alice@example.com')).toBeInTheDocument();
    await act(async () => read.resolve({ ...profile, first_name: 'Alicia', revision: 4 }));
    expect(screen.getByLabelText('First name')).toHaveValue('Alicia');
  });

  it('keeps what is typed before the profile has been read again', async () => {
    (await openProfile()).unmount();
    const read = deferred<UserProfile>();
    vi.mocked(getUserProfile).mockReturnValueOnce(read.promise);
    render(<ProfileSettings />);
    fireEvent.change(screen.getByLabelText('First name'), { target: { value: 'Ali' } });
    await act(async () => read.resolve({ ...profile, first_name: 'Alicia', revision: 4 }));
    expect(screen.getByLabelText('First name')).toHaveValue('Ali');
    // The server compares the revision the form started from, and refuses a save over a newer one.
    fireEvent.click(screen.getByRole('button', { name: 'Save' }));
    await waitFor(() =>
      expect(saveUserProfile).toHaveBeenCalledWith(
        expect.objectContaining({ first_name: 'Ali', expected_revision: 3 }),
        expect.any(AbortSignal),
      ),
    );
  });

  it('does not put back the profile from before a save', async () => {
    (await openProfile()).unmount();
    const read = deferred<UserProfile>();
    vi.mocked(getUserProfile).mockReturnValueOnce(read.promise);
    render(<ProfileSettings />);
    fireEvent.change(screen.getByLabelText('First name'), { target: { value: 'Ali' } });
    fireEvent.click(screen.getByRole('button', { name: 'Save' }));
    await screen.findByText('Profile saved.');
    await act(async () => read.resolve(profile));
    expect(screen.getByLabelText('First name')).toHaveValue('Ali');
  });

  it('goes on with the profile it opened with when reading it again fails', async () => {
    (await openProfile()).unmount();
    vi.mocked(getUserProfile).mockRejectedValueOnce(new Error('offline'));
    render(<ProfileSettings />);
    await waitFor(() => expect(getUserProfile).toHaveBeenCalledTimes(2));
    await act(async () => undefined);
    expect(screen.queryByRole('alert')).not.toBeInTheDocument();
    expect(screen.getByLabelText('First name')).toBeEnabled();
  });

  it('says the account is shown by its sign-up name until a name is saved here', async () => {
    const HINT =
      'Until you save a name here, you’re shown as “Jason”, the name you signed up with.';
    auth.user = { id: 'alice', identity: { user_name: 'Jason' } };
    vi.mocked(getUserProfile).mockResolvedValueOnce({ ...profile, first_name: '', last_name: '' });
    render(<ProfileSettings />);
    expect(await screen.findByText(HINT)).toBeInTheDocument();
    fireEvent.change(screen.getByLabelText('First name'), { target: { value: 'Jay' } });
    expect(screen.getByText(HINT)).toBeInTheDocument();
    fireEvent.click(screen.getByRole('button', { name: 'Save' }));
    await screen.findByText('Profile saved.');
    expect(screen.queryByText(HINT)).not.toBeInTheDocument();
  });

  it('fills in First and Last from the sign-up name, and offers Save only for a change', async () => {
    auth.user = { id: 'alice', identity: { user_name: 'Jason Lee Smith' } };
    vi.mocked(getUserProfile).mockResolvedValueOnce({ ...profile, first_name: '', last_name: '' });
    render(<ProfileSettings />);
    const first = await screen.findByDisplayValue('Jason');
    const last = screen.getByLabelText('Last name');
    const save = screen.getByRole('button', { name: 'Save' });
    expect(first).toBe(screen.getByLabelText('First name'));
    expect(last).toHaveValue('Lee Smith');
    expect(save).toBeDisabled();
    fireEvent.change(first, { target: { value: 'Jay' } });
    expectReady(save);
    fireEvent.change(first, { target: { value: ' Jason ' } });
    expect(save).toBeDisabled();
    fireEvent.change(first, { target: { value: '' } });
    expectReady(save);
    fireEvent.change(last, { target: { value: '' } });
    expect(save).toBeDisabled();
    fireEvent.change(first, { target: { value: 'Jay' } });
    fireEvent.change(last, { target: { value: 'Lee Smith' } });
    fireEvent.click(save);
    await screen.findByText('Profile saved.');
    expect(saveUserProfile).toHaveBeenCalledWith(
      { first_name: 'Jay', last_name: 'Lee Smith', expected_revision: 3 },
      expect.any(AbortSignal),
    );
    expect(first).toHaveValue('Jay');
    expect(save).toBeDisabled();
  });

  it('saves the filled-in names with a new picture', async () => {
    auth.user = { id: 'alice', identity: { user_name: 'Jason Lee' } };
    vi.mocked(getUserProfile).mockResolvedValueOnce({ ...profile, first_name: '', last_name: '' });
    render(<ProfileSettings />);
    await screen.findByDisplayValue('Jason');
    const file = new File([bytes(PNG, 'image bytes')], 'profile.png', { type: 'image/png' });
    fireEvent.change(screen.getByLabelText('Upload image'), { target: { files: [file] } });
    await screen.findByRole('img', { name: 'Your profile image' });
    fireEvent.click(screen.getByRole('button', { name: 'Save' }));
    await screen.findByText('Profile saved.');
    expect(saveUserProfile).toHaveBeenCalledWith(
      expect.objectContaining({ first_name: 'Jason', last_name: 'Lee' }),
      expect.any(AbortSignal),
    );
  });

  it('fills in nothing over a saved Last name alone', async () => {
    auth.user = { id: 'alice', identity: { user_name: 'Jason Lee' } };
    vi.mocked(getUserProfile).mockResolvedValueOnce({ ...profile, first_name: '' });
    render(<ProfileSettings />);
    await screen.findByDisplayValue('Yang');
    expect(screen.getByLabelText('First name')).toHaveValue('');
    expect(screen.getByRole('button', { name: 'Save' })).toBeDisabled();
  });

  it('keeps the drafts when the session is read again, and reads the profile once', async () => {
    auth.user = { id: 'alice', identity: { user_name: 'Jason Lee' } };
    vi.mocked(getUserProfile).mockResolvedValueOnce({ ...profile, first_name: '', last_name: '' });
    const view = render(<ProfileSettings />);
    const first = await screen.findByDisplayValue('Jason');
    fireEvent.change(first, { target: { value: 'Jay' } });
    const file = new File([bytes(PNG, 'image bytes')], 'profile.png', { type: 'image/png' });
    fireEvent.change(screen.getByLabelText('Upload image'), { target: { files: [file] } });
    await screen.findByRole('img', { name: 'Your profile image' });
    auth.user = { id: 'alice', identity: { user_name: 'Jason L. Lee' } };
    view.rerender(<ProfileSettings />);
    await act(async () => {});
    expect(getUserProfile).toHaveBeenCalledTimes(1);
    expect(first).toHaveValue('Jay');
    expect(screen.getByLabelText('Last name')).toHaveValue('Lee');
    expect(screen.getByRole('img', { name: 'Your profile image' })).toBeInTheDocument();
    expectReady(screen.getByRole('button', { name: 'Save' }));
  });

  it('says nothing of a sign-up name once a name is saved, or without one', async () => {
    auth.user = { id: 'alice', identity: { user_name: 'Jason' } };
    await openProfile();
    expect(screen.queryByText(/the name you signed up with/)).not.toBeInTheDocument();
    cleanup();
    auth.user = { id: 'alice', identity: { user_name: null } };
    vi.mocked(getUserProfile).mockResolvedValueOnce({ ...profile, first_name: '', last_name: '' });
    render(<ProfileSettings />);
    await screen.findByText('alice@example.com');
    expect(screen.queryByText(/the name you signed up with/)).not.toBeInTheDocument();
  });

  it('removes an uploaded picture with an explicit null update, cached before another view can refresh', async () => {
    vi.mocked(getUserProfile).mockResolvedValueOnce({
      ...profile,
      image_data_url: 'data:image/png;base64,eA==',
    });
    const editor = await openProfile();
    fireEvent.click(screen.getByRole('button', { name: 'Remove image' }));
    expect(screen.queryByRole('img', { name: 'Your profile image' })).not.toBeInTheDocument();
    expect(screen.getByRole('img', { name: 'Your Pokémon companion avatar' })).toHaveAttribute(
      'src',
      companion.dataUrl,
    );
    fireEvent.click(screen.getByRole('button', { name: 'Save' }));
    await screen.findByText('Profile saved.');
    expect(saveUserProfile).toHaveBeenCalledWith(
      expect.objectContaining({ image_data_url: null }),
      expect.any(AbortSignal),
    );
    editor.unmount();
    vi.mocked(getUserProfile).mockReturnValueOnce(new Promise(() => {}));
    const { result } = renderHook(() => useUserProfile('alice'));
    expect(result.current.loading).toBe(false);
    expect(result.current.profile).toMatchObject({ image_data_url: null, revision: 4 });
  });

  it('shows read-only email and persists editable names with the current revision', async () => {
    await openProfile();
    expect(screen.getByText('alice@example.com')).toBeInTheDocument();
    expect(screen.queryByRole('textbox', { name: 'Email' })).not.toBeInTheDocument();
    expect(screen.getByRole('button', { name: 'Save' })).toBeDisabled();
    expect(screen.getByRole('img', { name: 'Your Pokémon companion avatar' })).toHaveAttribute(
      'src',
      companion.dataUrl,
    );
    expect(screen.queryByRole('button', { name: 'Remove image' })).not.toBeInTheDocument();
    expect(saveUserProfile).not.toHaveBeenCalled();
    fireEvent.change(screen.getByLabelText('First name'), { target: { value: ' 沐昕 ' } });
    fireEvent.change(screen.getByLabelText('Last name'), { target: { value: '田' } });
    fireEvent.click(screen.getByRole('button', { name: 'Save' }));
    await screen.findByText('Profile saved.');
    expect(saveUserProfile).toHaveBeenCalledWith(
      { first_name: '沐昕', last_name: '田', expected_revision: 3 },
      expect.any(AbortSignal),
    );
    expect(screen.getByRole('button', { name: 'Save' })).toBeDisabled();
  });

  it('previews uploads and saves them only after Save is pressed', async () => {
    await openProfile();
    const file = new File([bytes(PNG, 'image bytes')], 'profile.png', { type: 'image/png' });
    fireEvent.change(screen.getByLabelText('Upload image'), { target: { files: [file] } });
    const image = await screen.findByRole('img', { name: 'Your profile image' });
    expect(image).toHaveAttribute('src', `data:image/png;base64,${btoa(`${PNG}image bytes`)}`);
    expect(saveUserProfile).not.toHaveBeenCalled();
    fireEvent.click(screen.getByRole('button', { name: 'Save' }));
    await screen.findByText('Profile saved.');
    expect(saveUserProfile).toHaveBeenCalledWith(
      expect.objectContaining({ image_data_url: image.getAttribute('src') }),
      expect.any(AbortSignal),
    );
    expect(screen.getByRole('button', { name: 'Save' })).toBeDisabled();
  });

  it.each([
    ['photo.jpg', 'image/jpeg', JPEG],
    ['photo.webp', 'image/webp', WEBP],
  ])('previews %s, whose bytes are the format its type names', async (name, type, head) => {
    await openProfile();
    const file = new File([bytes(head, 'photo')], name, { type });
    fireEvent.change(screen.getByLabelText('Upload image'), { target: { files: [file] } });
    expect(await screen.findByRole('img', { name: 'Your profile image' })).toHaveAttribute(
      'src',
      `data:${type};base64,${btoa(`${head}photo`)}`,
    );
    expect(screen.queryByRole('alert')).not.toBeInTheDocument();
  });

  it.each([
    [
      new File(['<svg/>'], 'image.svg', { type: 'image/svg+xml' }),
      'Choose a PNG, JPEG, or WebP image.',
    ],
    [
      new File([new Uint8Array(2 * 1024 * 1024 + 1)], 'large.png', { type: 'image/png' }),
      'Choose a nonempty image up to 2 MB.',
    ],
    [new File(['not an image at all'], 'notes.png', { type: 'image/png' }), READ_ERROR],
    [new File([bytes(PNG, 'not an image')], 'broken.png', { type: 'image/png' }), READ_ERROR],
    [new File([bytes(PNG, 'huge picture')], 'huge.png', { type: 'image/png' }), READ_ERROR],
    // A browser shows each of these, but the server refuses a type its bytes are not.
    [new File([bytes(JPEG, 'photo')], 'photo.png', { type: 'image/png' }), READ_ERROR],
  ])('rejects invalid files without changing the saved profile', async (file, message) => {
    await openProfile();
    fireEvent.change(screen.getByLabelText('Upload image'), { target: { files: [file] } });
    expect(await screen.findByRole('alert')).toHaveTextContent(message);
    expect(screen.queryByRole('img', { name: 'Your profile image' })).not.toBeInTheDocument();
    expect(screen.getByRole('img', { name: 'Your Pokémon companion avatar' })).toHaveAttribute(
      'src',
      companion.dataUrl,
    );
    expect(saveUserProfile).not.toHaveBeenCalled();
  });

  it.each([
    ['its bytes', new File([bytes(JPEG, 'photo')], 'photo.png', { type: 'image/png' }), READ_ERROR],
  ])(
    'saves another edit after a pick refused for %s, with the saved picture unchanged',
    async (_why, file, message) => {
      const photo = 'data:image/png;base64,eA==';
      vi.mocked(getUserProfile).mockResolvedValue({ ...profile, image_data_url: photo });
      vi.mocked(saveUserProfile).mockImplementation(async (value) => ({
        ...profile,
        image_data_url: photo,
        ...value,
        revision: 4,
      }));
      await openProfile();
      fireEvent.change(screen.getByLabelText('Upload image'), { target: { files: [file] } });
      expect(await screen.findByRole('alert')).toHaveTextContent(message);
      expect(screen.getByRole('img', { name: 'Your profile image' })).toHaveAttribute('src', photo);

      fireEvent.change(screen.getByLabelText('First name'), { target: { value: 'Alicia' } });
      expectReady(screen.getByRole('button', { name: 'Save' }));
      fireEvent.click(screen.getByRole('button', { name: 'Save' }));
      await screen.findByText('Profile saved.');
      expect(saveUserProfile).toHaveBeenCalledWith(
        { first_name: 'Alicia', last_name: 'Yang', expected_revision: 3 },
        expect.any(AbortSignal),
      );
      expect(screen.getByRole('img', { name: 'Your profile image' })).toHaveAttribute('src', photo);
      expect(screen.queryByRole('alert')).not.toBeInTheDocument();
    },
  );

  it('keeps Save blocked while the draft is a picture the server refused', async () => {
    vi.mocked(saveUserProfile).mockRejectedValueOnce(pictureRefused());
    vi.mocked(getUserProfile).mockResolvedValue({
      ...profile,
      image_data_url: 'data:image/png;base64,eA==',
    });
    await openProfile();
    const picked = new File([bytes(PNG, 'image bytes')], 'profile.png', { type: 'image/png' });
    fireEvent.change(screen.getByLabelText('Upload image'), { target: { files: [picked] } });
    const preview = `data:image/png;base64,${btoa(`${PNG}image bytes`)}`;
    await waitFor(() =>
      expect(screen.getByRole('img', { name: 'Your profile image' })).toHaveAttribute(
        'src',
        preview,
      ),
    );
    fireEvent.click(screen.getByRole('button', { name: 'Save' }));
    expect(await screen.findByRole('alert')).toHaveTextContent(READ_ERROR);

    fireEvent.change(screen.getByLabelText('First name'), { target: { value: 'Alicia' } });
    expect(screen.getByRole('button', { name: 'Save' })).toBeDisabled();
    const alerts = () => screen.getAllByRole('alert').map((alert) => alert.textContent);
    const svg = new File(['<svg/>'], 'image.svg', { type: 'image/svg+xml' });
    fireEvent.change(screen.getByLabelText('Upload image'), { target: { files: [svg] } });
    await waitFor(() =>
      expect(alerts()).toEqual([READ_ERROR, 'Choose a PNG, JPEG, or WebP image.']),
    );
    expect(screen.getByRole('img', { name: 'Your profile image' })).toHaveAttribute('src', preview);
    expect(screen.getByRole('button', { name: 'Save' })).toBeDisabled();
    const broken = new File([bytes(PNG, 'not an image')], 'broken.png', { type: 'image/png' });
    fireEvent.change(screen.getByLabelText('Upload image'), { target: { files: [broken] } });
    await waitFor(() => expect(screen.getByRole('button', { name: 'Remove image' })).toBeEnabled());
    expect(alerts()).toEqual([READ_ERROR]);
    expect(screen.getByRole('button', { name: 'Save' })).toBeDisabled();

    fireEvent.click(screen.getByRole('button', { name: 'Remove image' }));
    fireEvent.click(screen.getByRole('button', { name: 'Save' }));
    await screen.findByText('Profile saved.');
    expect(saveUserProfile).toHaveBeenLastCalledWith(
      { first_name: 'Alicia', last_name: 'Yang', expected_revision: 3, image_data_url: null },
      expect.any(AbortSignal),
    );
  });

  it('frees Save for another picture after a refusal, not for the refused file again', async () => {
    vi.mocked(saveUserProfile).mockRejectedValueOnce(pictureRefused());
    await openProfile();
    const upload = (name: string, body: string) =>
      fireEvent.change(screen.getByLabelText('Upload image'), {
        target: { files: [new File([bytes(PNG, body)], name, { type: 'image/png' })] },
      });
    const shown = (body: string) =>
      waitFor(() =>
        expect(screen.getByRole('img', { name: 'Your profile image' })).toHaveAttribute(
          'src',
          `data:image/png;base64,${btoa(`${PNG}${body}`)}`,
        ),
      );
    upload('large.png', 'refused bytes');
    await shown('refused bytes');
    fireEvent.click(screen.getByRole('button', { name: 'Save' }));
    expect(await screen.findByRole('alert')).toHaveTextContent(READ_ERROR);

    upload('large.png', 'refused bytes');
    await waitFor(() => expect(screen.getByRole('button', { name: 'Remove image' })).toBeEnabled());
    expect(screen.getByRole('alert')).toHaveTextContent(READ_ERROR);
    expect(screen.getByRole('button', { name: 'Save' })).toBeDisabled();

    upload('small.png', 'other bytes');
    await shown('other bytes');
    expect(screen.queryByRole('alert')).not.toBeInTheDocument();
    fireEvent.click(screen.getByRole('button', { name: 'Save' }));
    await screen.findByText('Profile saved.');
    expect(saveUserProfile).toHaveBeenLastCalledWith(
      expect.objectContaining({
        image_data_url: `data:image/png;base64,${btoa(`${PNG}other bytes`)}`,
      }),
      expect.any(AbortSignal),
    );
  });

  it('never holds Save back for the saved picture, even one the server once refused', async () => {
    const avatar = `data:image/png;base64,${btoa(`${PNG}avatar`)}`;
    // The server refuses the avatar, then keeps a photo as those very bytes:
    // what it saved, Save no longer sends.
    vi.mocked(saveUserProfile).mockImplementation(async (value) => ({
      ...profile,
      ...value,
      image_data_url: avatar,
      revision: value.expected_revision + 1,
    }));
    vi.mocked(saveUserProfile).mockRejectedValueOnce(pictureRefused());
    await openProfile();
    const upload = (body: string) =>
      fireEvent.change(screen.getByLabelText('Upload image'), {
        target: { files: [new File([bytes(PNG, body)], `${body}.png`, { type: 'image/png' })] },
      });
    const shown = (src: string) =>
      waitFor(() =>
        expect(screen.getByRole('img', { name: 'Your profile image' })).toHaveAttribute('src', src),
      );
    upload('avatar');
    await shown(avatar);
    fireEvent.click(screen.getByRole('button', { name: 'Save' }));
    expect(await screen.findByRole('alert')).toHaveTextContent(READ_ERROR);
    upload('photo');
    await shown(`data:image/png;base64,${btoa(`${PNG}photo`)}`);
    fireEvent.click(screen.getByRole('button', { name: 'Save' }));
    await screen.findByText('Profile saved.');
    expect(screen.getByRole('img', { name: 'Your profile image' })).toHaveAttribute('src', avatar);

    fireEvent.change(screen.getByLabelText('Last name'), { target: { value: 'Tian' } });
    expect(screen.queryByRole('alert')).not.toBeInTheDocument();
    expectReady(screen.getByRole('button', { name: 'Save' }));
    fireEvent.click(screen.getByRole('button', { name: 'Save' }));
    await screen.findByText('Profile saved.');
    expect(saveUserProfile).toHaveBeenLastCalledWith(
      { first_name: 'Alice', last_name: 'Tian', expected_revision: 4 },
      expect.any(AbortSignal),
    );
  });

  it('blames a name the server refuses on the save, and saves the picture once it is fixed', async () => {
    vi.mocked(saveUserProfile).mockRejectedValueOnce(nameRefused());
    await openProfile();
    const photo = `data:image/png;base64,${btoa(`${PNG}photo`)}`;
    const file = new File([bytes(PNG, 'photo')], 'photo.png', { type: 'image/png' });
    fireEvent.change(screen.getByLabelText('Upload image'), { target: { files: [file] } });
    await waitFor(() =>
      expect(screen.getByRole('img', { name: 'Your profile image' })).toHaveAttribute('src', photo),
    );
    // A pasted tab: the input keeps it, and trim() leaves one inside a name.
    fireEvent.change(screen.getByLabelText('First name'), { target: { value: 'Ali\tcia' } });
    fireEvent.click(screen.getByRole('button', { name: 'Save' }));
    expect(await screen.findByRole('alert')).toHaveTextContent(SAVE_ERROR);
    expect(screen.queryByText(READ_ERROR)).not.toBeInTheDocument();

    fireEvent.change(screen.getByLabelText('First name'), { target: { value: 'Alicia' } });
    expectReady(screen.getByRole('button', { name: 'Save' }));
    fireEvent.click(screen.getByRole('button', { name: 'Save' }));
    await screen.findByText('Profile saved.');
    expect(saveUserProfile).toHaveBeenLastCalledWith(
      { first_name: 'Alicia', last_name: 'Yang', expected_revision: 3, image_data_url: photo },
      expect.any(AbortSignal),
    );
  });

  it('says a save that removes the picture failed for a refused name, not for a picture', async () => {
    vi.mocked(getUserProfile).mockResolvedValue({
      ...profile,
      image_data_url: 'data:image/png;base64,eA==',
    });
    vi.mocked(saveUserProfile).mockRejectedValueOnce(nameRefused());
    await openProfile();
    fireEvent.click(screen.getByRole('button', { name: 'Remove image' }));
    // U+0085 is a control character, and trim() keeps it.
    fireEvent.change(screen.getByLabelText('First name'), { target: { value: 'Alice\u0085' } });
    fireEvent.click(screen.getByRole('button', { name: 'Save' }));
    expect(await screen.findByRole('alert')).toHaveTextContent(SAVE_ERROR);
    expect(screen.queryByText(READ_ERROR)).not.toBeInTheDocument();
    expect(saveUserProfile).toHaveBeenCalledWith(
      { first_name: 'Alice\u0085', last_name: 'Yang', expected_revision: 3, image_data_url: null },
      expect.any(AbortSignal),
    );
    expectReady(screen.getByRole('button', { name: 'Save' }));
  });

  it('keeps unsaved changes on failure and can retry', async () => {
    vi.mocked(saveUserProfile).mockRejectedValueOnce(new Error('offline'));
    await openProfile();
    fireEvent.change(screen.getByLabelText('First name'), { target: { value: 'Draft' } });
    fireEvent.click(screen.getByRole('button', { name: 'Save' }));
    await screen.findByText('Could not save your profile. Your edits are kept. Please try again.');
    expect(screen.getByLabelText('First name')).toHaveValue('Draft');
    fireEvent.click(screen.getByRole('button', { name: 'Save' }));
    await screen.findByText('Profile saved.');
    expect(saveUserProfile).toHaveBeenCalledTimes(2);
  });

  it('requires reviewing a newer profile after a conflict', async () => {
    vi.mocked(saveUserProfile).mockRejectedValueOnce(new APIError('conflict', 'changed', 409));
    await openProfile();
    fireEvent.change(screen.getByLabelText('Last name'), { target: { value: 'Draft' } });
    fireEvent.click(screen.getByRole('button', { name: 'Save' }));
    await screen.findByText(/Your profile changed elsewhere/);
    expect(screen.getByLabelText('Last name')).toHaveValue('Draft');
    expect(screen.getByRole('button', { name: 'Save' })).toBeDisabled();
    vi.mocked(getUserProfile).mockResolvedValue({ ...profile, last_name: 'Updated', revision: 4 });
    fireEvent.click(screen.getByRole('button', { name: 'Reload profile' }));
    await screen.findByDisplayValue('Updated');
    expect(screen.getByRole('button', { name: 'Save' })).toBeDisabled();
  });

  it('drops a picture still being read when the profile is reloaded', async () => {
    const photo = 'data:image/png;base64,eA==';
    vi.mocked(getUserProfile).mockResolvedValue({ ...profile, image_data_url: photo });
    vi.mocked(saveUserProfile)
      .mockRejectedValueOnce(pictureRefused())
      .mockRejectedValueOnce(new APIError('conflict', 'changed', 409));
    await openProfile();
    const upload = (body: string) =>
      fireEvent.change(screen.getByLabelText('Upload image'), {
        target: { files: [new File([bytes(PNG, body)], 'photo.png', { type: 'image/png' })] },
      });
    const shown = (src: string) =>
      waitFor(() =>
        expect(screen.getByRole('img', { name: 'Your profile image' })).toHaveAttribute('src', src),
      );
    upload('refused bytes');
    await shown(`data:image/png;base64,${btoa(`${PNG}refused bytes`)}`);
    fireEvent.click(screen.getByRole('button', { name: 'Save' }));
    expect(await screen.findByRole('alert')).toHaveTextContent(READ_ERROR);
    upload('other bytes');
    await shown(`data:image/png;base64,${btoa(`${PNG}other bytes`)}`);
    fireEvent.click(screen.getByRole('button', { name: 'Save' }));
    await screen.findByText(/Your profile changed elsewhere/);

    // The refused picture again, with Reload pressed before it is read.
    vi.mocked(getUserProfile).mockResolvedValue({ ...profile, image_data_url: photo, revision: 4 });
    upload('refused bytes');
    fireEvent.click(screen.getByRole('button', { name: 'Reload profile' }));
    await waitFor(() => expect(screen.getByRole('button', { name: 'Remove image' })).toBeEnabled());
    // Time for the read and the decode to land, had the reload left them running.
    await act(() => new Promise((resolve) => setTimeout(resolve, 50)));
    expect(screen.queryByRole('alert')).not.toBeInTheDocument();
    expect(screen.getByRole('img', { name: 'Your profile image' })).toHaveAttribute('src', photo);
    expect(screen.getByRole('button', { name: 'Save' })).toBeDisabled();
  });

  it('retries initial loading and keeps the form disabled until it succeeds', async () => {
    vi.mocked(getUserProfile).mockRejectedValueOnce(new Error('offline'));
    render(<ProfileSettings />);
    await screen.findByText('Could not load your profile. Please try again.');
    expect(screen.getByLabelText('First name')).toBeDisabled();
    fireEvent.click(screen.getByRole('button', { name: 'Retry' }));
    await screen.findByDisplayValue('Alice');
    expect(screen.getByLabelText('First name')).toBeEnabled();
  });

  it('clears drafts and aborts requests when the account changes', async () => {
    let resolveOld: ((value: UserProfile) => void) | undefined;
    vi.mocked(saveUserProfile).mockImplementationOnce(
      () =>
        new Promise((resolve) => {
          resolveOld = resolve;
        }),
    );
    const view = await openProfile();
    fireEvent.change(screen.getByLabelText('First name'), { target: { value: 'Private draft' } });
    fireEvent.click(screen.getByRole('button', { name: 'Save' }));
    const signal = vi.mocked(saveUserProfile).mock.calls[0][1];
    auth.user = { id: 'bob' };
    vi.mocked(getUserProfile).mockResolvedValue({
      ...profile,
      email: 'bob@example.com',
      first_name: 'Bob',
      companion: 'pikachu',
      companion_chosen: false,
      companion_data_url: 'data:image/svg+xml,<svg id="bob-companion"></svg>',
    });
    view.rerender(<ProfileSettings />);
    await screen.findByDisplayValue('Bob');
    expect(signal?.aborted).toBe(true);
    await act(async () => resolveOld?.({ ...profile, first_name: 'Private draft' }));
    expect(screen.getByLabelText('First name')).toHaveValue('Bob');
    expect(screen.queryByText('alice@example.com')).not.toBeInTheDocument();
    expect(screen.getByRole('img', { name: 'Your Pokémon companion avatar' })).toHaveAttribute(
      'src',
      'data:image/svg+xml,<svg id="bob-companion"></svg>',
    );
  });
});
