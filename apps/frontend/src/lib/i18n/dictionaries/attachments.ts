// The files a composer carries: each one's chip while it uploads, the reason
// when the composer refuses it before sending, and what it says when files
// dropped on it cannot be read.

export const attachmentsEn = {
  'attach.uploading': 'uploading…',
  'attach.fileCount': '{count} files',
  'attach.remove': 'Remove {name}',
  'attach.dropUnreadableOne': '1 dropped item was not attached: it could not be read.',
  'attach.dropUnreadable': '{count} dropped items were not attached: they could not be read.',
  'attach.dropTooDeepOne': '1 dropped item was not attached: it is more than {depth} folders deep.',
  'attach.dropTooDeep':
    '{count} dropped items were not attached: they are more than {depth} folders deep.',
  'attach.errorPath': 'unusable path',
  'attach.errorEmpty': 'empty, not attached',
  'attach.errorFileTooLarge': 'over {limit}, not attached',
  'attach.errorTotalTooLarge': 'over the {limit} total, not attached',
  'attach.errorTooMany': 'over {limit} files, not attached',
  'attach.dropFailed': 'Could not read dropped files',
};
