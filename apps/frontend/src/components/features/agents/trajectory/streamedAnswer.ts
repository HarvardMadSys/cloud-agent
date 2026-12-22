import { boundedLine } from './trajectory';
import type { AssistantBlock, StoredEvent, TrajectoryStep } from './trajectorySteps';

/**
 * Grow an answer's step by one streamed piece, or start its text over. An answer in `cut` keeps
 * its cut one-line preview until a piece rewrites the text, so a long answer is not read whole
 * again for every piece.
 */
function growAnswer(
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
 * The answers whose complete message is read, by preview, each with what shows it. A piece read
 * after that message adds nothing and shows no answer of its own. Chat and the Trajectory both
 * read answer pieces by this rule.
 */
export class CompletedAnswers<T> {
  private readonly answers = new Map<string, T>();

  complete(previewKey: string, answer: T): void {
    this.answers.set(previewKey, answer);
  }

  answerOf(previewKey: string): T | undefined {
    return this.answers.get(previewKey);
  }
}

/**
 * A Trajectory read's answers, by preview key: one step per answer still being written, grown by
 * its pieces until the complete message takes its place.
 */
export class AnswerSteps {
  // The key of the step that shows each complete answer.
  private readonly completed = new CompletedAnswers<string>();
  // Answers whose one-line preview is already cut (see growAnswer).
  private readonly cut = new WeakSet<TrajectoryStep>();

  constructor(private readonly byKey: Map<string, TrajectoryStep>) {}

  /**
   * Add a piece to its answer's step; false when the piece starts its answer. A piece read after
   * the complete message only joins the records of the step that shows it.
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
   * Read an answer's complete message, shown by the step `answerKey`. Returns the step that showed
   * the answer while it was written, if there was one.
   */
  complete(previewKey: string, answerKey: string): TrajectoryStep | undefined {
    this.completed.complete(previewKey, answerKey);
    const step = this.byKey.get(previewKey);
    this.byKey.delete(previewKey);
    return step;
  }
}
