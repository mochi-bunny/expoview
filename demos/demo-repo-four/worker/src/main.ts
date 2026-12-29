import { buildEmail } from "./emails.ts";
import { nextJob, type Job } from "./queue.ts";
import { sendWithRetry } from "./retry.ts";

/** Send every email that is due and return how many were sent. */
export async function runDueJobs(
  jobs: Job[],
  now: number,
  deliver: (email: ReturnType<typeof buildEmail>) => Promise<void>
): Promise<number> {
  let sent = 0;
  for (let job = nextJob(jobs, now); job; job = nextJob(jobs, now)) {
    const email = buildEmail(job);
    await sendWithRetry(() => deliver(email));
    sent++;
  }
  return sent;
}

if (import.meta.main) {
  const jobs: Job[] = [{ id: 1, kind: "receipt", email: "sam@example.com", runAt: 0 }];
  await runDueJobs(jobs, Date.now(), async (email) => console.log(`${email.to}: ${email.subject}`));
}
