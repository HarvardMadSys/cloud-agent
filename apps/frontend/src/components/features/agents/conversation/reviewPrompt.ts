// Downloaded when Review is pressed, so that its texts stay out of the task page's first load.
import type { AgentJobApi } from '@/lib/api/agents';
import { isNamedProject } from '@/lib/temporaryWorkspace';
import type { AgentJob } from '../types';

/** How each review's prompt begins, by which a review is known among the side chats. */
export const REVIEW_OPENING = 'You are an independent code-review subagent for';
const REVIEW_FOCUS =
  'Focus on actionable bugs introduced by these changes: correctness, regressions, security, and missing validation. Inspect surrounding code and tests to confirm findings. Report each finding with severity, file path and line, its impact, and a concrete explanation. If there are no findings, say so and mention any material validation gaps.';
const REVIEW_READ_ONLY =
  'Keep this review read-only. Do not modify repository files, apply fixes, commit, push, or create or update pull requests. Return the review findings in this chat.';

/** A project's chat has a folder, a starting commit and a pull request for each repository. */
function projectReviewPrompt(job: AgentJob): string {
  const repositories = job.repositories ?? [];
  const pullRequests = job.workspacePullRequests ?? [];
  const lines = repositories.map(({ repo, mountPath, baseSha }) => {
    const urls = pullRequests
      .filter((pr) => pr.repo.toLowerCase() === repo.toLowerCase())
      .map((pr) => pr.url);
    return [
      `- ${repo} in \`/workspace/${mountPath}\``,
      baseSha ? `original source base ${baseSha}` : 'original source base not recorded',
      urls.length > 0 ? `pull request ${urls.join(', ')}` : 'no pull request',
    ].join('; ');
  });
  const unknownBase = repositories.some(({ baseSha }) => !baseSha)
    ? ' Where no base is recorded, use the commit that the repository was first checked out at: `git -C <folder> rev-list --walk-reflogs HEAD | tail -n 1`.'
    : '';
  return [
    `${REVIEW_OPENING} the project ${job.projectName ?? 'of this chat'}. Review its code changes in all of these repositories:\n${lines.join('\n')}`,
    `Compare each repository's folder in the current shared workspace against its original source base.${unknownBase} The source branch in each is ${job.branch}. Include branch commits, staged and unstaged changes, and relevant untracked files.`,
    "Review with local Git, inside each repository folder: `/workspace` itself is not a repository. Do not fetch the pull requests from GitHub: the workspace already holds every change they contain. For example, with that repository's folder and base, use `git -C <folder> diff <base>` for committed, staged, and unstaged changes, `git -C <folder> log <base>..HEAD` for branch commits, and `git -C <folder> status` for untracked files. Also check that the repositories still agree on what they share, such as API contracts.",
    REVIEW_FOCUS,
    REVIEW_READ_ONLY,
  ].join('\n\n');
}

/** What Review asks of its agent. */
export function codeReviewPrompt(job: AgentJob, sourceJobs: AgentJobApi[]): string {
  if (isNamedProject(job.repo)) return projectReviewPrompt(job);
  // A PR review covers every turn, so it compares against the conversation's first base, not a
  // later turn's.
  const original = sourceJobs
    .filter((turn) => turn.thread_id === job.threadId)
    .reduce<AgentJobApi | undefined>((first, turn) => {
      if (!first || turn.turn_no < first.turn_no) return turn;
      return first;
    }, undefined);
  const baseSha = original?.base_sha || job.baseSha;
  const baseRef = original?.base_ref || job.baseRef;
  // The workspace already holds every reviewed change; GitHub would only have an older or
  // different copy.
  return [
    `${REVIEW_OPENING} ${job.repo}. Review the code changes for ${job.prUrl ?? job.workspacePrUrl}.`,
    `Compare the current shared workspace against the original source base ${baseSha}${baseRef ? ` (${baseRef})` : ''}. The source branch is ${job.branch}. Include branch commits, staged and unstaged changes, and relevant untracked files.`,
    `Review with local Git. Do not fetch the pull request from GitHub: the workspace already holds every change it contains. For example, use \`git diff ${baseSha}\` for committed, staged, and unstaged changes, \`git log ${baseSha}..HEAD\` for branch commits, and \`git status\` for untracked files.`,
    REVIEW_FOCUS,
    REVIEW_READ_ONLY,
  ].join('\n\n');
}
