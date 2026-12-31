import { describe, expect, it } from 'vitest';
import { withoutReminders } from './reminders';

describe('withoutReminders', () => {
  it('leaves a reply without notices as it is', () => {
    const text = 'Done.\n\n\n\nThe `<b>` tag is <i>fine</i>.';
    expect(withoutReminders(text)).toBe(text);
  });

  it('drops a notice with its end and the blank lines it leaves', () => {
    expect(
      withoutReminders(
        '5 of 8 done.\n\n<system-reminder>\nAgents are reporting.\n</system-reminder>\n\nNext.',
      ),
    ).toBe('5 of 8 done.\n\nNext.');
  });

  it('drops a notice in the middle of a line', () => {
    expect(withoutReminders('A <system-reminder>x</system-reminder>B')).toBe('A B');
  });

  it('drops a notice without an end to the end of its paragraph', () => {
    expect(
      withoutReminders(
        '6 of 8 done.\n<system-reminder> The following Agents: a29e\n**Progress [2/5]**\n\n## API routes',
      ),
    ).toBe('6 of 8 done.\n\n## API routes');
    expect(withoutReminders('7 of 8 done!\n<system-reminder> Agents: ae0b')).toBe('7 of 8 done!');
  });

  it('keeps the line of a fence after a notice without an end', () => {
    expect(withoutReminders('Text <system-reminder>open\n```\ncode\n```')).toBe(
      'Text \n```\ncode\n```',
    );
  });

  it('drops an end whose start is not in the reply', () => {
    expect(withoutReminders('10. **Foundation** - logging</result-reminder>\n\nDone.')).toBe(
      '10. **Foundation** - logging\n\nDone.',
    );
  });

  it('keeps notices in code', () => {
    const text =
      'Claude Code wraps notices like `<system-reminder>`:\n\n```\n<system-reminder>\nhi\n</system-reminder>\n```\n\nThat is all.';
    expect(withoutReminders(text)).toBe(text);
  });

  it('drops a notice outside code and keeps the one inside', () => {
    expect(
      withoutReminders('<system-reminder>x</system-reminder>Use `</system-reminder>` to close.'),
    ).toBe('Use `</system-reminder>` to close.');
  });

  it('keeps the blank lines of code beside a dropped notice', () => {
    expect(withoutReminders('<system-reminder>x</system-reminder>\n\n~~~\na\n\n\n\nb\n~~~')).toBe(
      '~~~\na\n\n\n\nb\n~~~',
    );
  });

  it('leaves nothing of a reply that was only a notice', () => {
    expect(withoutReminders('<system-reminder>\nonly\n</system-reminder>\n')).toBe('');
  });
});
