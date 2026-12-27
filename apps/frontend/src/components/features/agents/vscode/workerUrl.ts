/** Stands in for `Worker` where only the bundled file's address is wanted (`next.config.js`). */
export class WorkerUrl {
  readonly href: string;

  constructor(url: string | URL) {
    this.href = String(url);
  }
}
