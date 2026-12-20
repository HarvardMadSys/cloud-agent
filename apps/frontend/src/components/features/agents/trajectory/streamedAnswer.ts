import { boundedLine } from './trajectory';
import type { AssistantBlock, StoredEvent, TrajectoryStep } from './trajectorySteps';

/**
 * Grow an answer's step by one streamed piece, or start its text over.
 *
 * A one-line preview cut at its limit is final for text that only grows:
 * whatever is appended lies past the part it shows. So an answer in `cut` keeps
 * its preview until a piece rewrites the text, and a long answer is not read
 * whole again for every piece that lands.
 */
export function growAnswer(
  step: { blocks?: AssistantBlock[]; detail: string },
  piece: string,
  rewrite: boolean,
  cut: WeakSet<object>,
): void {
  const text = rewrite ? piece : (step.blocks?.[0]?.text ?? '') + piece;
  step.blocks = [{ type: 'text', text, channel: 'summary' }];
  if (rewrite || !cut.has(step)) {
    const line = boundedLine(text);
    step.detail = line.text;
    if (line.full) cut.add(step);
    else cut.delete(step);
  }
}

/**
 * The answers whose complete message is read, by preview, each with what
 * shows it. A piece read after its answer's complete message adds nothing to
 * that answer and shows no answer of its own: hosts used to send what their
 * redactor still held back of each answer when the attempt ended, after the
 * turn's result, and each such piece ("a", "am") read as an answer of its own.
 * The chat transcript and Trajectory both read answer pieces by this rule.
 */
export class CompletedAnswers<T> {
  private readonly answers = new Map<string, T>();

  /** Keep an answer whose complete message is read, as what shows it. */
  complete(previewKey: string, answer: T): void {
    this.answers.set(previewKey, answer);
  }

  /** What shows the answer a piece belongs to, once that answer is complete. */
  answerOf(previewKey: string): T | undefined {
    return this.answers.get(previewKey);
  }
}

/**
 * A Trajectory read's answers, by preview key: one step per answer still being
 * written, kept in the read's `byKey` and grown by its pieces, until the
 * complete message with the same preview id takes its place.
 */
export class AnswerSteps {
  // The key of the step that shows each complete answer.
  private readonly completed = new CompletedAnswers<string>();
  // Answers whose one-line preview is already cut (see growAnswer).
  private readonly cut = new WeakSet<TrajectoryStep>();

  constructor(private readonly byKey: Map<string, TrajectoryStep>) {}

  /**
   * Add a piece to its answer's step; false when the piece starts its answer.
   * A piece read after the complete message only joins the records of the
   * step that shows it, so Raw and the export still reach it.
   */
  addPiece(previewKey: string, event: StoredEvent, text: string, rewrite: boolean): boolean {
    const answerKey = this.completed.answerOf(previewKey);
    const step = this.byKey.get(answerKey ?? previewKey);
    if (!step?.blocks) return false;
    step.sourceEvents.push(event);
    if (answerKey === undefined) growAnswer(step, text, rewrite, this.cut);
    return true;
  }

  /**
   * Read an answer's complete message, shown by the step `answerKey`. Returns
   * the step that showed the answer while it was written, if there was one.
   */
  complete(previewKey: string, answerKey: string): TrajectoryStep | undefined {
    this.completed.complete(previewKey, answerKey);
    const step = this.byKey.get(previewKey);
    this.byKey.delete(previewKey);
    return step;
  }
}
