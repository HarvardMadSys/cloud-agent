'use client';

import { ErrorText } from '@/components/ui/ErrorText';
import { useCallback, useEffect, useRef, useState, type RefObject } from 'react';
import { useAuth, useT } from '@/components/providers';
import { getUserProfile, saveUserProfile, type UserProfile } from '@/lib/api/userProfile';
import { APIError } from '@/lib/utils/errors';
import { AvatarGuide } from '@/components/features/profile/AvatarGuide';
import { AvatarImage } from '@/components/features/profile/AvatarImage';
import { CompanionRow } from '@/components/features/profile/CompanionRow';
import {
  formNames,
  PROFILE_NAME_MAX_LENGTH,
  profileName,
  type ProfileNames,
} from '@/components/features/profile/accountName';
import {
  cacheUserProfile,
  lastUserProfile,
  useLastUserProfile,
} from '@/components/features/profile/useUserProfile';
import { Button, buttonClass } from '@/components/ui/Button';
import { RetryNotice } from '@/components/ui/RetryNotice';
import { SECTION_HEADING } from '@/components/ui/Section';
import { SettingsGroup, SettingsRow } from '@/components/ui/SettingsRows';

const MAX_IMAGE_BYTES = 2 * 1024 * 1024;
/**
 * The types the server keeps (`_IMAGE_FORMATS` in the backend's `profile/user_profile.py`), each
 * with the leading bytes it must have there.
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
 * The type of the 422 by which the server refuses the picture (`IMAGE_REFUSED` in the backend's
 * `api/user_profile.py`); a refused name is a 422 with no type.
 */
const IMAGE_REFUSED = 'invalid_profile_image';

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
 * Whether the server would keep this image, as far as the browser can tell. A file's type comes
 * from its name, so its bytes are checked too.
 */
async function usable(url: string, type: string): Promise<boolean> {
  const data = url.indexOf(',') + 1;
  // 24 base64 characters are the first 18 bytes, enough for every type's.
  const head = atob(url.slice(data, data + 24));
  return Boolean(IMAGE_TYPES.get(type)?.(head)) && (await decodes(url));
}

const INPUT = 'ui-input w-56 max-w-full grow';

/** Whether Save would send the picture the server already refused. */
function isRefused(
  draft: string | null,
  refused: string | null,
  saved: string | null | undefined,
): boolean {
  return refused !== null && draft === refused && draft !== saved;
}

/**
 * Whether the names typed differ both from those the form started with (`shown`, perhaps the
 * sign-up name filled in) and from the `saved` ones.
 */
function namesChanged(first: string, last: string, shown: ProfileNames, saved: ProfileNames) {
  const differs = (names: ProfileNames) =>
    first.trim() !== names.first_name || last.trim() !== names.last_name;
  return differs(shown) && differs(saved);
}

type ImageError = 'type' | 'size' | 'read';

/**
 * `picked`: why the last pick was refused; it never became the draft. `refused`: the draft is the
 * picture the server refused at Save, which reads as an unreadable pick and is said once.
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
 * While Save has focus it is marked aria-disabled instead of disabled, since a browser takes focus
 * from a disabled button.
 */
function SaveButton({ ready, saving }: { ready: boolean; saving: boolean }) {
  const t = useT();
  const [focused, setFocused] = useState(false);
  return (
    <button
      type="submit"
      className={`${buttonClass('primary')} ui-button-held`}
      disabled={!ready && !focused}
      aria-disabled={!ready && focused}
      aria-busy={saving}
      onFocus={() => setFocused(true)}
      onBlur={(event) => {
        // When the window loses focus, Save gets it back on return.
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
  return (
    <section aria-labelledby="profile-heading" className="mt-10">
      <div className="flex min-h-8 items-center">
        <h2
          ref={heading}
          id="profile-heading"
          tabIndex={-1}
          className={`${SECTION_HEADING} focus:outline-none`}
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

/** Says the sign-up name the app shows until a name is saved here. */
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
        <RetryNotice
          // Keyed so that each failed read is announced again.
          message={<span key={failedReads}>{t(`settings.profile.error.${error}`)}</span>}
          label={error === 'conflict' ? t('settings.profile.reload') : undefined}
          busy={loading}
          onRetry={error === 'save' ? undefined : onReload}
        />
      ) : null}
      {notice ? <p role="status">{t('settings.profile.saved')}</p> : null}
    </>
  );
}

/** The companion as last picked, which is saved apart from the form. */
function useCompanionPicture(userId: string, saved: UserProfile | null): string | undefined {
  return (useLastUserProfile(userId) ?? saved)?.companion_data_url;
}

function ProfileEditor({
  userId,
  signUpName,
  heading,
}: {
  userId: string;
  /** Filled in for First and Last until a name is saved. */
  signUpName?: string | null;
  /** Takes focus once the alert's Reload or Retry has read the profile. */
  heading: RefObject<HTMLHeadingElement>;
}) {
  const t = useT();
  // The form opens with the profile the app has, as the account menu shows it, and reads it again.
  const [kept] = useState(() => lastUserProfile(userId));
  const [saved, setSaved] = useState<UserProfile | null>(kept);
  const companion = useCompanionPicture(userId, saved);
  // The names the form started from: the saved ones, or the sign-up name.
  const [shownNames, setShownNames] = useState<ProfileNames>(() =>
    kept ? formNames(kept, signUpName) : { first_name: '', last_name: '' },
  );
  const [firstName, setFirstName] = useState(shownNames.first_name);
  const [lastName, setLastName] = useState(shownNames.last_name);
  const [image, setImage] = useState<string | null>(kept?.image_data_url ?? null);
  const [loading, setLoading] = useState(kept === null);
  const [saving, setSaving] = useState(false);
  const [readingImage, setReadingImage] = useState(false);
  const [reload, setReload] = useState(0);
  const [error, setError] = useState<'load' | 'save' | 'conflict' | null>(null);
  const [imageError, setImageError] = useState<ImageError | null>(null);
  // The picture the server refused at Save, which blocks Save while it is the draft.
  const [refusedImage, setRefusedImage] = useState<string | null>(null);
  const imageRefused = isRefused(image, refusedImage, saved?.image_data_url);
  const [notice, setNotice] = useState(false);
  const input = useRef<HTMLInputElement>(null);
  const upload = useRef<HTMLButtonElement>(null);
  // The alert's button stays until the profile is read again, then focus moves to the heading: a
  // browser drops focus from a removed or disabled button.
  const [toHeading, setToHeading] = useState(false);
  const [failedReads, setFailedReads] = useState(0);
  const reader = useRef<FileReader | null>(null);
  const savingRequest = useRef<AbortController | null>(null);
  // A ref, so a refreshed identity neither re-reads the profile nor replaces the drafts.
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

  const dirty =
    saved !== null &&
    (namesChanged(firstName, lastName, shownNames, saved) || image !== saved.image_data_url);
  /** Whether the form holds something of the owner's that a read behind it must not replace. */
  const edited = useRef(false);
  useEffect(() => {
    edited.current = dirty || readingImage;
  }, [dirty, readingImage]);

  /** The read under way. A save ends it: it may hold the profile from before. */
  const reading = useRef<AbortController | null>(null);
  useEffect(() => {
    const controller = new AbortController();
    reading.current = controller;
    // Behind the profile the form opened with.
    const behind = reload === 0 && kept !== null;
    if (!behind) {
      // A file still being read must not land on the profile read here.
      reader.current?.abort();
      reader.current = null;
      setReadingImage(false);
      setLoading(true);
      setImageError(null);
      setRefusedImage(null);
      setNotice(false);
    }
    void getUserProfile(controller.signal)
      .then((profile) => {
        if (controller.signal.aborted) return;
        // What was typed meanwhile stays. If the profile has changed too, Save says so (409).
        if (behind && edited.current) return;
        applyProfile(profile);
        setError(null);
        if (reload) setToHeading(true);
      })
      .catch(() => {
        // The form goes on with what it opened with: Save checks that it is still the latest.
        if (controller.signal.aborted || behind) return;
        setError('load');
        setFailedReads((count) => count + 1);
      })
      .finally(() => {
        if (!controller.signal.aborted) setLoading(false);
      });
    return () => controller.abort();
  }, [applyProfile, kept, reload]);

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

  // While saving, the fields are read-only, not disabled, so they keep focus.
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
    reading.current?.abort();
    const controller = new AbortController();
    savingRequest.current = controller;
    setSaving(true);
    setError(null);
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
          description={t('settings.profile.imageHelp')}
          descriptionId="profile-image-help"
          details={
            imageError || imageRefused ? (
              <ImageAlerts picked={imageError} refused={imageRefused} />
            ) : null
          }
        >
          <div className="flex h-10 w-10 shrink-0 items-center justify-center overflow-hidden rounded-full bg-surface-muted text-base text-foreground">
            <AvatarImage imageDataUrl={image} companionDataUrl={companion} />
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
          <Button
            ref={upload}
            className="shrink-0"
            disabled={disabled}
            // Waiting, not disabled, so it keeps focus.
            held={readingImage}
            onClick={() => input.current?.click()}
          >
            {readingImage ? t('settings.profile.reading') : t('settings.profile.upload')}
          </Button>
          {image ? (
            <Button
              look="ghost"
              className="ui-ghost-end shrink-0"
              disabled={disabled || readingImage}
              onClick={() => {
                setImage(null);
                setImageError(null);
                setNotice(false);
                // Remove goes with the picture, so Upload takes focus.
                upload.current?.focus();
              }}
            >
              {t('settings.profile.remove')}
            </Button>
          ) : null}
        </SettingsRow>
        <CompanionRow userId={userId} disabled={disabled} />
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
        {/* Always there, so an alert in it keeps its place and its button focus. */}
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
