// @vitest-environment jsdom
import '@testing-library/jest-dom/vitest';
import { act, cleanup, fireEvent, render, screen, waitFor, within } from '@testing-library/react';
import { afterEach, beforeEach, expect, it, vi } from 'vitest';
import { getUserProfile, saveUserProfile, type UserProfile } from '@/lib/api/userProfile';
import { APIError } from '@/lib/utils/errors';
import { ProfileSettings } from './ProfileSettings';

// Save, and the name field Enter was pressed in, keep focus while the profile
// is saved and after: a browser takes focus from a disabled control. So do
// Upload image while a picked file is read, and the alert's Reload or Try
// again while the profile is read again. When Remove image goes with the
// picture, or the alert once the profile is read, focus moves to Upload image
// or to the section's heading: a browser takes focus from a removed control.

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
  companion_data_url: 'data:image/svg+xml,<svg id="alice-companion"></svg>',
};

/** A save held open until the test answers it. */
function heldSave() {
  let resolve!: (value: UserProfile) => void;
  let reject!: (cause: Error) => void;
  vi.mocked(saveUserProfile).mockImplementation(
    () =>
      new Promise((ok, fail) => {
        resolve = ok;
        reject = fail;
      }),
  );
  return {
    answer: (value: UserProfile) => act(async () => resolve(value)),
    refuse: (cause: Error) => act(async () => reject(cause)),
  };
}

async function rename(firstName: string) {
  render(<ProfileSettings />);
  const field = await screen.findByDisplayValue('Alice');
  fireEvent.change(field, { target: { value: firstName } });
  return field;
}

/** Move focus as the owner would, by Tab or a click. */
const focus = (control: HTMLElement) => act(() => control.focus());

/** Press Save as a keyboard user would: it has focus, and it is clicked. */
function pressSave() {
  const save = screen.getByRole('button', { name: 'Save' });
  focus(save);
  fireEvent.click(save);
  return save;
}

/** Save keeps focus with nothing to send, and a press sends nothing more. */
function keepsFocusUnsent(save: HTMLElement, calls: number) {
  expect(save).toHaveAttribute('aria-disabled', 'true');
  expect(save).toBeEnabled();
  expect(save).toHaveFocus();
  fireEvent.click(save);
  expect(saveUserProfile).toHaveBeenCalledTimes(calls);
}

/** A read of the profile held open until the test answers it. */
function heldRead() {
  let resolve!: (value: UserProfile) => void;
  let reject!: (cause: Error) => void;
  vi.mocked(getUserProfile).mockImplementationOnce(
    () =>
      new Promise((ok, fail) => {
        resolve = ok;
        reject = fail;
      }),
  );
  return {
    answer: (value: UserProfile) => act(async () => resolve(value)),
    refuse: (cause: Error) => act(async () => reject(cause)),
  };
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
  keepsFocusUnsent(button, 1);

  await save.answer({ ...profile, first_name: 'Alicia', revision: 4 });
  expect(await screen.findByText('Profile saved.')).toBeVisible();
  expect(button).toHaveTextContent('Save');
  keepsFocusUnsent(button, 1);

  // With focus on another control, Save is disabled again, as it was.
  focus(screen.getByLabelText('Last Name'));
  expect(button).toBeDisabled();
});

it('keeps focus on Save when the save is refused for a newer profile', async () => {
  const save = heldSave();
  await rename('Alicia');
  const button = pressSave();
  await save.refuse(new APIError('conflict', 'changed', 409));
  expect(await screen.findByText(/Your profile changed elsewhere/)).toBeVisible();
  keepsFocusUnsent(button, 1);
});

it('keeps focus in the field Enter was pressed in, read-only until the profile is saved', async () => {
  const save = heldSave();
  const field = await rename('Alicia');
  focus(field);
  // What Enter in a text field does: submit the form it belongs to.
  fireEvent.submit(field.closest('form')!);
  expect(saveUserProfile).toHaveBeenCalledTimes(1);
  expect(field).toBeEnabled();
  expect(field).toHaveAttribute('readonly');
  expect(field).toHaveFocus();
  expect(screen.getByLabelText('Last Name')).toHaveAttribute('readonly');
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
  focus(remove);
  fireEvent.click(remove);
  expect(screen.queryByRole('button', { name: 'Remove image' })).toBeNull();
  expect(screen.getByRole('button', { name: 'Upload image' })).toHaveFocus();
});

it('keeps focus on Upload image while the picked file is read, and opens no second picker', async () => {
  render(<ProfileSettings />);
  await screen.findByDisplayValue('Alice');
  const picker = vi.spyOn(HTMLInputElement.prototype, 'click').mockImplementation(() => {});
  const upload = screen.getByRole('button', { name: 'Upload image' });
  focus(upload);
  fireEvent.click(upload);
  expect(picker).toHaveBeenCalledTimes(1);
  // What the picker does once a file is chosen.
  const png = Uint8Array.from('\x89PNG\r\n\x1a\nphoto', (char) => char.charCodeAt(0));
  fireEvent.change(screen.getByLabelText('Upload image'), {
    target: { files: [new File([png], 'photo.png', { type: 'image/png' })] },
  });
  expect(upload).toHaveTextContent('Reading image…');
  expect(upload).toHaveAttribute('aria-disabled', 'true');
  expect(upload).toBeEnabled();
  expect(upload).toHaveFocus();
  fireEvent.click(upload);
  expect(picker).toHaveBeenCalledTimes(1);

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
  focus(reload);
  fireEvent.click(reload);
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

it('keeps focus on Try again when the profile still cannot be read', async () => {
  vi.mocked(getUserProfile).mockRejectedValueOnce(new Error('offline'));
  render(<ProfileSettings />);
  const failed = 'Could not load your profile. Please try again.';
  const alert = await screen.findByRole('alert');
  const said = within(alert).getByText(failed);

  const read = heldRead();
  const retry = screen.getByRole('button', { name: 'Try again' });
  focus(retry);
  fireEvent.click(retry);
  expect(screen.getByRole('alert')).toHaveTextContent(failed);
  expect(retry).toHaveAttribute('aria-disabled', 'true');
  expect(retry).toHaveFocus();

  await read.refuse(new Error('offline'));
  expect(screen.getByRole('alert')).toBe(alert);
  // Put there anew, to be said again in the same words.
  expect(within(alert).getByText(failed)).not.toBe(said);
  expect(retry).toHaveAttribute('aria-disabled', 'false');
  expect(retry).toHaveFocus();
});
