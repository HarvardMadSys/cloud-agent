import { describe, expect, it } from 'vitest';
import type { AgentJob } from '../types';
import { codeReviewPrompt } from './reviewPrompt';

const API_BASE = 'a'.repeat(40);
const WEB_BASE = 'b'.repeat(40);

/** As `recordedJob` makes it of a project's turn: `repo` is the project's key, without a base. */
const projectJob = {
  threadId: 'athr_1',
  turnNo: 1,
  repo: ':project:aproj_1234567890abcdef',
  projectName: 'Checkout Stack',
  repositories: [
    { repo: 'org/api', mountPath: 'api', baseSha: API_BASE, ordinal: 0 },
    { repo: 'org/web', mountPath: 'frontend', baseSha: WEB_BASE, ordinal: 1 },
    { repo: 'org/docs', mountPath: 'docs', ordinal: 2 },
  ],
  workspacePullRequests: [
    { repo: 'org/api', number: 101, url: 'https://github.com/org/api/pull/101', draft: false },
    { repo: 'Org/Web', number: 202, url: 'https://github.com/org/web/pull/202', draft: false },
  ],
  prUrl: 'https://github.com/org/api/pull/101',
  baseSha: '',
  branch: 'agent/athr_1',
} as unknown as AgentJob;

describe('codeReviewPrompt', () => {
  it("names each of a project's repositories with its folder, base and pull request", () => {
    const prompt = codeReviewPrompt(projectJob, []);

    expect(prompt).toContain('the project Checkout Stack');
    expect(prompt).toContain(
      `- org/api in \`/workspace/api\`; original source base ${API_BASE}; pull request https://github.com/org/api/pull/101`,
    );
    expect(prompt).toContain(
      `- org/web in \`/workspace/frontend\`; original source base ${WEB_BASE}; pull request https://github.com/org/web/pull/202`,
    );
    expect(prompt).toContain(
      '- org/docs in `/workspace/docs`; original source base not recorded; no pull request',
    );
    expect(prompt).toContain('git -C <folder> rev-list --walk-reflogs HEAD | tail -n 1');
    expect(prompt).not.toContain(':project:');
    expect(prompt).not.toContain('undefined');
    expect(prompt).not.toContain('git diff `');
  });

  it('says nothing of an unknown base when every base is known', () => {
    const repositories = projectJob.repositories!.slice(0, 2);
    const prompt = codeReviewPrompt({ ...projectJob, repositories }, []);

    expect(prompt).not.toContain('reflog');
    expect(prompt).not.toContain('not recorded');
  });
});
