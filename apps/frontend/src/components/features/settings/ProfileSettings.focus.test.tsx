// @vitest-environment jsdom
import '@testing-library/jest-dom/vitest';
import { act, cleanup, fireEvent, render, screen } from '@testing-library/react';
import { afterEach, beforeEach, expect, it, vi } from 'vitest';
import { getUserProfile, saveUserProfile, type UserProfile } from '@/lib/api/userProfile';
import { APIError } from '@/lib/utils/errors';
import { ProfileSettings } from './ProfileSettings';

// Save, and the name field Enter was pressed in, keep focus while the profile
// is saved and after: a browser takes focus from a disabled control.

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

beforeEach(() => {
  vi.mocked(getUserProfile).mockResolvedValue(profile);
});
afterEach(() => {
  cleanup();
  vi.resetAllMocks();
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
