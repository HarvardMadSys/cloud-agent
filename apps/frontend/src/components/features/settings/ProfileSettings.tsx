'use client';

import { ErrorText } from '@/components/ui/ErrorText';
import { useCallback, useEffect, useRef, useState, type RefObject } from 'react';
import { useAuth, useT } from '@/components/providers';
import { getUserProfile, saveUserProfile, type UserProfile } from '@/lib/api/userProfile';
import { APIError } from '@/lib/utils/errors';
import { AvatarGuide } from '@/components/features/profile/AvatarGuide';
import { AvatarImage } from '@/components/features/profile/AvatarImage';
import {
  formNames,
  PROFILE_NAME_MAX_LENGTH,
  profileName,
  type ProfileNames,
} from '@/components/features/profile/accountName';
import { cacheUserProfile } from '@/components/features/profile/useUserProfile';
import { SettingsGroup, SettingsRow } from './layout';

const MAX_IMAGE_BYTES = 2 * 1024 * 1024;
/**
 * The types the server keeps (`_IMAGE_FORMATS` in the backend's
 * `profile/user_profile.py`), each with the first bytes by which its image
 * library (Pillow) knows that format. The server refuses an image whose bytes
 * are another format than its type says, though a browser shows it anyway. A
 * JPEG holding several pictures (MPO) starts as any JPEG does, and the server
 * takes it as one.
 */
const IMAGE_TYPES = new Map<string, (head: string) => boolean>([
  ['image/png', (head) => head.startsWith('\x89PNG\r\n\x1a\n')],
  ['image/jpeg', (head) => head.startsWith('\xff\xd8\xff')],
  [
    'image/webp',
    (head) =>
      head.startsWith('RIFF') &&
      head.slice(8, 12) === 'WEBP' &&
      ['VP8 ', 'VP8X', 'VP8L'].includes(head.slice(12, 16)),
  ],
]);
/** The server's bound (`MAX_PROFILE_IMAGE_PIXELS`). */
const MAX_IMAGE_PIXELS = 16_000_000;
/**
 * The type of the 422 by which the server refuses the picture (`IMAGE_REFUSED`
 * in the backend's `api/user_profile.py`). A name it refuses is a 422 too,
 * with no type, and says nothing about the picture.
 */
const IMAGE_REFUSED = 'invalid_profile_image';

/** Whether the browser can show this image within the server's pixel bound. */
function decodes(url: string): Promise<boolean> {
  return new Promise((resolve) => {
    const probe = new Image();
    probe.onload = () => {
      const pixels = probe.naturalWidth * probe.naturalHeight;
      resolve(pixels > 0 && pixels <= MAX_IMAGE_PIXELS);
    };
    probe.onerror = () => resolve(false);
    probe.src = url;
  });
}

/**
 * Whether the server would keep this image, as far as the browser can tell:
 * its bytes are the format its type names, and it decodes within the bound.
 * A file's type comes from its name, so a renamed file that is no image, or
 * an image of another format, reached the preview and was refused at Save.
 */
async function usable(url: string, type: string): Promise<boolean> {
  const data = url.indexOf(',') + 1;
  // 24 base64 characters are the first 18 bytes, enough for every type's.
  const head = atob(url.slice(data, data + 24));
  return Boolean(IMAGE_TYPES.get(type)?.(head)) && (await decodes(url));
}

// About 14rem beside the row's label, and the row's whole width where it wraps.
const INPUT = 'ui-input w-56 max-w-full grow';

/**
 * Whether Save would send `draft`, the picture the server refused at Save,
 * `refused`. Save sends no picture while the draft is the `saved` one, so the
 * saved picture holds nothing back, even when it is the one once refused.
 */
function isRefused(
  draft: string | null,
  refused: string | null,
  saved: string | null | undefined,
): boolean {
  return refused !== null && draft === refused && draft !== saved;
}

/**
 * Whether the names typed are a change for Save to send: they differ from
 * those the form started with (`shown`, the saved names or the sign-up name
 * filled in for them), and from the `saved` ones. Emptying both filled-in
 * fields changes nothing: no name is what is saved.
 */
function namesChanged(first: string, last: string, shown: ProfileNames, saved: ProfileNames) {
  const differs = (names: ProfileNames) =>
    first.trim() !== names.first_name || last.trim() !== names.last_name;
  return differs(shown) && differs(saved);
}

type ImageError = 'type' | 'size' | 'read';

/**
 * What is wrong with the picture. `picked` is why the last pick was refused:
 * that file never became the draft. `refused` means the draft is the picture
 * the server refused at Save, which is why Save waits, so that is said for as
 * long as it is true, whatever was picked since. It reads as a pick refused
 * for its contents does, and the two are said once.
 */
function ImageAlerts({ picked, refused }: { picked: ImageError | null; refused: boolean }) {
  const t = useT();
  const alert = (reason: ImageError) => (
    <ErrorText role="alert" className="text-[13px] leading-5">
      {t(`settings.profile.imageError.${reason}`)}
    </ErrorText>
  );
  return (
    <>
      {refused && picked !== 'read' ? alert('read') : null}
      {picked ? alert(picked) : null}
    </>
  );
}

/**
 * Save. Pressing it leaves it nothing to send: while the profile is saved,
 * once it is, and after a refusal that waits for a reload or another picture.
 * A browser takes focus from a disabled button, so while Save has focus it is
 * marked aria-disabled instead, and a press does nothing (the form's save
 * returns). Once focus moves to another control, it is disabled as before.
 */
function SaveButton({ ready, saving }: { ready: boolean; saving: boolean }) {
  const t = useT();
  const [focused, setFocused] = useState(false);
  return (
    <button
      type="submit"
      className="ui-button ui-button-primary min-h-8 aria-disabled:cursor-not-allowed aria-disabled:opacity-50"
      disabled={!ready && !focused}
      aria-disabled={!ready && focused}
      onFocus={() => setFocused(true)}
      onBlur={(event) => {
        // Only for another control: when the window loses focus, Save gets it
        // back on return.
        if (event.relatedTarget) setFocused(false);
      }}
    >
      {saving ? t('settings.profile.saving') : t('settings.profile.save')}
    </button>
  );
}

export function ProfileSettings() {
  const { state } = useAuth();
  const t = useT();
  const heading = useRef<HTMLHeadingElement>(null);
  // The section as `SettingsSection` draws one, with a heading that can take focus.
  return (
    <section aria-labelledby="profile-heading" className="mt-10">
      <div className="flex min-h-8 items-center">
        <h2
          ref={heading}
          id="profile-heading"
          tabIndex={-1}
          className="text-[13px] font-medium leading-5 text-secondary focus:outline-none"
        >
          {t('settings.profile.title')}
        </h2>
      </div>
      {state.user?.id ? (
        <ProfileEditor
          key={state.user.id}
          userId={state.user.id}
          signUpName={state.user.identity?.user_name}
          heading={heading}
        />
      ) : (
        <SettingsGroup>
          <SettingsRow description={t('settings.profile.signIn')} />
        </SettingsGroup>
      )}
    </section>
  );
}

/**
 * The name given at sign-up, which the app shows for the account until a name
 * is saved here (`accountDisplayName`). Said while the saved profile has none,
 * so the name the Account page and the account menu show is never a mystery.
 */
function SignUpNameHint({
  saved,
  signUpName,
}: {
  saved: UserProfile | null;
  signUpName: string | null | undefined;
}) {
  const t = useT();
  const name = signUpName?.trim();
  if (!saved || !name || profileName(saved)) return null;
  return <p>{t('settings.profile.signUpName', { name })}</p>;
}

/**
 * What the last load or save came to: its failure, with a way to read the
 * profile again, or "saved".
 */
function ProfileStatus({
  error,
  failedReads,
  loading,
  notice,
  onReload,
}: {
  error: 'load' | 'save' | 'conflict' | null;
  failedReads: number;
  loading: boolean;
  notice: boolean;
  onReload: () => void;
}) {
  const t = useT();
  return (
    <>
      {error ? (
        <ErrorText as="div" role="alert" className="flex min-w-0 flex-wrap items-center gap-2">
          {/* Put there anew by each failed read, to be said again in the same words. */}
          <span key={failedReads}>{t(`settings.profile.error.${error}`)}</span>
          {error === 'load' || error === 'conflict' ? (
            <button
              type="button"
              className="ui-button ui-button-secondary min-h-8 aria-disabled:cursor-not-allowed aria-disabled:opacity-50"
              aria-disabled={loading}
              onClick={() => {
                if (!loading) onReload();
              }}
            >
              {error === 'load' ? t('settings.profile.retry') : t('settings.profile.reload')}
            </button>
          ) : null}
        </ErrorText>
      ) : null}
      {notice ? <p role="status">{t('settings.profile.saved')}</p> : null}
    </>
  );
}

function ProfileEditor({
  userId,
  signUpName,
  heading,
}: {
  userId: string;
  /**
   * The name given at sign-up, shown for the account until one is saved here,
   * and filled in for First and Last meanwhile.
   */
  signUpName?: string | null;
  /** Takes focus once the alert's Reload or Try again has read the profile. */
  heading: RefObject<HTMLHeadingElement>;
}) {
  const t = useT();
  const [saved, setSaved] = useState<UserProfile | null>(null);
  const [firstName, setFirstName] = useState('');
  const [lastName, setLastName] = useState('');
  // The names the form started from: the saved ones, or the sign-up name
  // filled in for them. Save waits until the names typed differ from these.
  const [shownNames, setShownNames] = useState<ProfileNames>({
    first_name: '',
    last_name: '',
  });
  const [image, setImage] = useState<string | null>(null);
  const [loading, setLoading] = useState(true);
  const [saving, setSaving] = useState(false);
  const [readingImage, setReadingImage] = useState(false);
  const [reload, setReload] = useState(0);
  const [error, setError] = useState<'load' | 'save' | 'conflict' | null>(null);
  // Why the last pick was refused. A file refused when it is picked never
  // becomes the draft, so this blocks nothing.
  const [imageError, setImageError] = useState<ImageError | null>(null);
  // The picture the server refused at Save. Save waits, and says why, while
  // it is still the draft: another picture, or none, frees it; the same file
  // picked again does not. A reload forgets it.
  const [refusedImage, setRefusedImage] = useState<string | null>(null);
  const imageRefused = isRefused(image, refusedImage, saved?.image_data_url);
  const [notice, setNotice] = useState(false);
  const input = useRef<HTMLInputElement>(null);
  const upload = useRef<HTMLButtonElement>(null);
  // The alert's Reload or Try again stays, waiting, until the profile is read
  // again: a browser takes focus from a disabled button and from one removed.
  // Read, the alert goes, and focus moves to the section's heading; refused,
  // the alert says so again, with focus still on its button.
  const [toHeading, setToHeading] = useState(false);
  const [failedReads, setFailedReads] = useState(0);
  const reader = useRef<FileReader | null>(null);
  const savingRequest = useRef<AbortController | null>(null);
  // Read when a profile arrives, not a dependency of reading it: a refreshed
  // identity neither reads the profile again nor replaces the drafts.
  const latestSignUpName = useRef(signUpName);
  useEffect(() => {
    latestSignUpName.current = signUpName;
  }, [signUpName]);

  const applyProfile = useCallback(
    (profile: UserProfile) => {
      cacheUserProfile(userId, profile);
      setSaved(profile);
      const names = formNames(profile, latestSignUpName.current);
      setShownNames(names);
      setFirstName(names.first_name);
      setLastName(names.last_name);
      setImage(profile.image_data_url);
    },
    [userId],
  );

  useEffect(() => {
    const controller = new AbortController();
    // A reload replaces the drafts, a file still being read among them: it
    // must not land on the profile read here, after it.
    reader.current?.abort();
    reader.current = null;
    setReadingImage(false);
    setLoading(true);
    setImageError(null);
    setRefusedImage(null);
    setNotice(false);
    void getUserProfile(controller.signal)
      .then((profile) => {
        if (controller.signal.aborted) return;
        applyProfile(profile);
        setError(null);
        if (reload) setToHeading(true);
      })
      .catch(() => {
        if (controller.signal.aborted) return;
        setError('load');
        setFailedReads((count) => count + 1);
      })
      .finally(() => {
        if (!controller.signal.aborted) setLoading(false);
      });
    return () => controller.abort();
  }, [applyProfile, reload]);

  useEffect(() => {
    if (!toHeading) return;
    setToHeading(false);
    // Focus the owner moved elsewhere meanwhile stays.
    const active = document.activeElement;
    if (!active || active === document.body) heading.current?.focus();
  }, [heading, toHeading]);

  useEffect(
    () => () => {
      savingRequest.current?.abort();
      reader.current?.abort();
      reader.current = null;
    },
    [],
  );

  const chooseImage = (file?: File) => {
    if (!file) return;
    reader.current?.abort();
    reader.current = null;
    setReadingImage(false);
    setImageError(null);
    setNotice(false);
    if (!IMAGE_TYPES.has(file.type)) {
      setImageError('type');
      return;
    }
    if (!file.size || file.size > MAX_IMAGE_BYTES) {
      setImageError('size');
      return;
    }
    const next = new FileReader();
    reader.current = next;
    setReadingImage(true);
    next.onload = () => {
      if (reader.current !== next) return;
      const url = next.result;
      const checked = typeof url === 'string' ? usable(url, file.type) : Promise.resolve(false);
      void checked.then((ok) => {
        // Another file, a reload, or leaving the page took over meanwhile.
        if (reader.current !== next) return;
        // A picture the server refused, picked again, needs nothing here:
        // its refusal is said for as long as it is the draft.
        if (ok) setImage(url as string);
        else setImageError('read');
        setReadingImage(false);
        reader.current = null;
      });
    };
    next.onerror = () => {
      if (reader.current !== next) return;
      setImageError('read');
      setReadingImage(false);
      reader.current = null;
    };
    next.readAsDataURL(file);
  };

  const dirty =
    saved !== null &&
    (namesChanged(firstName, lastName, shownNames, saved) || image !== saved.image_data_url);
  // While the profile is saved, the name fields are read-only, not disabled:
  // Enter in one saves, and a browser takes focus from a disabled field.
  const unloaded = loading || !saved;
  const disabled = unloaded || saving;

  const save = async () => {
    if (
      !saved ||
      !dirty ||
      disabled ||
      readingImage ||
      imageRefused ||
      error === 'conflict' ||
      savingRequest.current
    )
      return;
    const controller = new AbortController();
    savingRequest.current = controller;
    setSaving(true);
    setError(null);
    // What a refused pick said is about a file this save does not send.
    setImageError(null);
    setNotice(false);
    try {
      const profile = await saveUserProfile(
        {
          first_name: firstName.trim(),
          last_name: lastName.trim(),
          expected_revision: saved.revision,
          ...(image !== saved.image_data_url ? { image_data_url: image } : {}),
        },
        controller.signal,
      );
      if (!controller.signal.aborted) {
        applyProfile(profile);
        setNotice(true);
      }
    } catch (cause) {
      if (!controller.signal.aborted) {
        if (cause instanceof APIError && cause.statusCode === 409) setError('conflict');
        else if (
          cause instanceof APIError &&
          cause.code === IMAGE_REFUSED &&
          image !== saved.image_data_url
        ) {
          setRefusedImage(image);
        } else setError('save');
      }
    } finally {
      if (!controller.signal.aborted) {
        setSaving(false);
        savingRequest.current = null;
      }
    }
  };

  return (
    <form
      aria-busy={loading || saving}
      onSubmit={(event) => {
        event.preventDefault();
        void save();
      }}
    >
      <SettingsGroup>
        <SettingsRow
          title={t('settings.profile.image')}
          description={
            <div id="profile-image-help">
              <p>{t('settings.profile.imageHelp')}</p>
              <p>{t('settings.profile.defaultImageHelp')}</p>
            </div>
          }
          details={
            imageError || imageRefused ? (
              <ImageAlerts picked={imageError} refused={imageRefused} />
            ) : null
          }
        >
          <div className="flex h-10 w-10 shrink-0 items-center justify-center overflow-hidden rounded-full bg-surface-muted text-base text-foreground">
            <AvatarImage imageDataUrl={image} companionDataUrl={saved?.companion_data_url} />
          </div>
          <input
            ref={input}
            type="file"
            accept="image/png,image/jpeg,image/webp"
            className="hidden"
            tabIndex={-1}
            aria-label={t('settings.profile.upload')}
            aria-describedby="profile-image-help"
            disabled={disabled}
            onChange={(event) => {
              chooseImage(event.target.files?.[0]);
              event.target.value = '';
            }}
          />
          <button
            ref={upload}
            type="button"
            className="ui-button ui-button-secondary min-h-8 shrink-0 aria-disabled:cursor-not-allowed aria-disabled:opacity-50"
            disabled={disabled}
            // Waiting, not disabled, while the picked file is read: it keeps focus.
            aria-disabled={readingImage}
            onClick={() => {
              if (!readingImage) input.current?.click();
            }}
          >
            {readingImage ? t('settings.profile.reading') : t('settings.profile.upload')}
          </button>
          {image ? (
            <button
              type="button"
              className="ui-button ui-button-ghost ui-ghost-end min-h-8 shrink-0"
              disabled={disabled || readingImage}
              onClick={() => {
                setImage(null);
                setImageError(null);
                setNotice(false);
                // Remove image goes with the picture: Upload image takes focus.
                upload.current?.focus();
              }}
            >
              {t('settings.profile.remove')}
            </button>
          ) : null}
        </SettingsRow>
        <AvatarGuide />
        <SettingsRow
          fill
          title={<label htmlFor="profile-first-name">{t('settings.profile.firstName')}</label>}
        >
          <input
            id="profile-first-name"
            name="given-name"
            autoComplete="given-name"
            maxLength={PROFILE_NAME_MAX_LENGTH}
            className={INPUT}
            value={firstName}
            disabled={unloaded}
            readOnly={saving}
            onChange={(event) => {
              setFirstName(event.target.value);
              setNotice(false);
            }}
          />
        </SettingsRow>
        <SettingsRow
          fill
          title={<label htmlFor="profile-last-name">{t('settings.profile.lastName')}</label>}
        >
          <input
            id="profile-last-name"
            name="family-name"
            autoComplete="family-name"
            maxLength={PROFILE_NAME_MAX_LENGTH}
            className={INPUT}
            value={lastName}
            disabled={unloaded}
            readOnly={saving}
            onChange={(event) => {
              setLastName(event.target.value);
              setNotice(false);
            }}
          />
        </SettingsRow>
        <SettingsRow title={t('settings.profile.email')} titleId="profile-email-label">
          <p
            aria-labelledby="profile-email-label"
            className="min-w-0 break-all text-[13px] leading-5 text-muted"
          >
            {loading ? t('settings.profile.loading') : (saved?.email ?? '—')}
          </p>
        </SettingsRow>
        {/* The left side is always there: an alert in it keeps its place, and its button focus. */}
        <SettingsRow
          description={
            <>
              <SignUpNameHint saved={saved} signUpName={signUpName} />
              <ProfileStatus
                error={error}
                failedReads={failedReads}
                loading={loading}
                notice={notice}
                onReload={() => setReload((value) => value + 1)}
              />
            </>
          }
        >
          <SaveButton
            ready={!disabled && dirty && !readingImage && !imageRefused && error !== 'conflict'}
            saving={saving}
          />
        </SettingsRow>
      </SettingsGroup>
    </form>
  );
}
