export type Wait = (ms: number) => Promise<void>;

const sleep: Wait = (ms) => new Promise((done) => setTimeout(done, ms));

/** Send something, trying again if it fails. */
export async function sendWithRetry(
  send: () => Promise<void>,
  attempts = 4,
  delayMs = 500,
  wait: Wait = sleep
): Promise<void> {
  for (let attempt = 1; ; attempt++) {
    try {
      return await send();
    } catch (error) {
      if (attempt >= attempts) throw error;
      await wait(delayMs);
    }
  }
}
