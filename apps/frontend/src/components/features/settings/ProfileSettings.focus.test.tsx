// @vitest-environment jsdom
import '@testing-library/jest-dom/vitest';
import { act, cleanup, fireEvent, render, screen, waitFor, within } from '@testing-library/react';
import { afterEach, beforeEach, expect, it, vi } from 'vitest';
import { getUserProfile, saveUserProfile, type UserProfile } from '@/lib/api/userProfile';
import { APIError } from '@/lib/utils/errors';
import { ProfileSettings } from './ProfileSettings';
import { expectWaiting, held, press } from '@/test/heldRequest';

// A browser takes focus from a disabled control, and from a removed one.

vi.mock('@/components/providers/AuthProvider', () => ({
  useAuth: () => ({ state: { user: { id: 'alice' } } }),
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

function heldSave() {
  const request = held<UserProfile>();
  vi.mocked(saveUserProfile).mockReturnValue(request.promise);
  return request;
}

async function rename(firstName: string) {
  render(<ProfileSettings />);
  const field = await screen.findByDisplayValue('Alice');
  fireEvent.change(field, { target: { value: firstName } });
  return field;
}

const focus = (control: HTMLElement) => act(() => control.focus());

function pressSave() {
  const save = screen.getByRole('button', { name: 'Save' });
  press(save);
  return save;
}

function heldRead() {
  const request = held<UserProfile>();
  vi.mocked(getUserProfile).mockReturnValueOnce(request.promise);
  return request;
}

/** jsdom decodes no image: each one decodes, a moment later, as a small picture. */
class DecodingImage {
  onload: (() => void) | null = null;
  naturalWidth = 64;
  naturalHeight = 64;
  set src(_url: string) {
    setTimeout(() => this.onload?.());
  }
}

beforeEach(() => {
  vi.stubGlobal('Image', DecodingImage);
  vi.mocked(getUserProfile).mockResolvedValue(profile);
});
afterEach(() => {
  cleanup();
  vi.resetAllMocks();
  vi.unstubAllGlobals();
});

it('keeps focus on Save while the profile is saved, sends it once, and once it is saved', async () => {
  const save = heldSave();
  await rename('Alicia');
  const button = pressSave();
  expect(button).toHaveTextContent('Saving…');
  expectWaiting(button, saveUserProfile, 1);

  await save.answer({ ...profile, first_name: 'Alicia', revision: 4 });
  expect(await screen.findByText('Profile saved.')).toBeVisible();
  expect(button).toHaveTextContent('Save');
  expectWaiting(button, saveUserProfile, 1);

  focus(screen.getByLabelText('Last name'));
  expect(button).toBeDisabled();
});

it('keeps focus on Save when the save is refused for a newer profile', async () => {
  const save = heldSave();
  await rename('Alicia');
  const button = pressSave();
  await save.refuse(new APIError('conflict', 'changed', 409));
  expect(await screen.findByText(/Your profile changed elsewhere/)).toBeVisible();
  expectWaiting(button, saveUserProfile, 1);
});

it('keeps focus in the field Enter was pressed in, read-only until the profile is saved', async () => {
  const save = heldSave();
  const field = await rename('Alicia');
  focus(field);
  fireEvent.submit(field.closest('form')!);
  expect(saveUserProfile).toHaveBeenCalledTimes(1);
  expect(field).toBeEnabled();
  expect(field).toHaveAttribute('readonly');
  expect(field).toHaveFocus();
  expect(screen.getByLabelText('Last name')).toHaveAttribute('readonly');
  fireEvent.submit(field.closest('form')!);
  expect(saveUserProfile).toHaveBeenCalledTimes(1);

  await save.answer({ ...profile, first_name: 'Alicia', revision: 4 });
  expect(await screen.findByText('Profile saved.')).toBeVisible();
  expect(field).not.toHaveAttribute('readonly');
  expect(field).toHaveValue('Alicia');
  expect(field).toHaveFocus();
});

it('moves focus to Upload image once Remove image goes with the picture', async () => {
  vi.mocked(getUserProfile).mockResolvedValue({
    ...profile,
    image_data_url: 'data:image/png;base64,eA==',
  });
  render(<ProfileSettings />);
  const remove = await screen.findByRole('button', { name: 'Remove image' });
  await waitFor(() => expect(remove).toBeEnabled());
  press(remove);
  expect(screen.queryByRole('button', { name: 'Remove image' })).toBeNull();
  expect(screen.getByRole('button', { name: 'Upload image' })).toHaveFocus();
});

it('keeps focus on Upload image while the picked file is read, and opens no second picker', async () => {
  render(<ProfileSettings />);
  await screen.findByDisplayValue('Alice');
  const picker = vi.spyOn(HTMLInputElement.prototype, 'click').mockImplementation(() => {});
  const upload = screen.getByRole('button', { name: 'Upload image' });
  press(upload);
  expect(picker).toHaveBeenCalledTimes(1);
  const png = Uint8Array.from('\x89PNG\r\n\x1a\nphoto', (char) => char.charCodeAt(0));
  fireEvent.change(screen.getByLabelText('Upload image'), {
    target: { files: [new File([png], 'photo.png', { type: 'image/png' })] },
  });
  expect(upload).toHaveTextContent('Reading image…');
  expectWaiting(upload, picker);

  await waitFor(() => expect(upload).toHaveTextContent('Upload image'));
  expect(screen.getByRole('button', { name: 'Remove image' })).toBeInTheDocument();
  expect(upload).toHaveAttribute('aria-disabled', 'false');
  expect(upload).toHaveFocus();
  picker.mockRestore();
});

it('keeps the alert and its Reload while the profile is read again, then moves focus to the heading', async () => {
  vi.mocked(saveUserProfile).mockRejectedValueOnce(new APIError('conflict', 'changed', 409));
  await rename('Alicia');
  pressSave();
  expect(await screen.findByText(/Your profile changed elsewhere/)).toBeVisible();

  const read = heldRead();
  const reload = screen.getByRole('button', { name: 'Reload profile' });
  press(reload);
  expect(getUserProfile).toHaveBeenCalledTimes(2);
  expect(screen.getByRole('alert')).toHaveTextContent(/Your profile changed elsewhere/);
  expect(reload).toHaveAttribute('aria-disabled', 'true');
  expect(reload).toHaveFocus();
  fireEvent.click(reload);
  expect(getUserProfile).toHaveBeenCalledTimes(2);

  await read.answer({ ...profile, first_name: 'Alicia', revision: 4 });
  expect(screen.queryByRole('alert')).toBeNull();
  expect(screen.getByRole('heading', { name: 'Profile' })).toHaveFocus();
});

it('keeps focus on Retry when the profile still cannot be read', async () => {
  vi.mocked(getUserProfile).mockRejectedValueOnce(new Error('offline'));
  render(<ProfileSettings />);
  const failed = 'Could not load your profile. Please try again.';
  const alert = await screen.findByRole('alert');
  const said = within(alert).getByText(failed);

  const read = heldRead();
  const retry = screen.getByRole('button', { name: 'Retry' });
  press(retry);
  expect(screen.getByRole('alert')).toHaveTextContent(failed);
  expect(retry).toHaveAttribute('aria-disabled', 'true');
  expect(retry).toHaveFocus();

  await read.refuse(new Error('offline'));
  expect(screen.getByRole('alert')).toBe(alert);
  expect(within(alert).getByText(failed)).not.toBe(said);
  expect(retry).toHaveAttribute('aria-disabled', 'false');
  expect(retry).toHaveFocus();
});
