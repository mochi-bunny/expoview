import type { Job } from "./queue.ts";

/** Write the email for a job. */
export function buildEmail(job: Job): { to: string; subject: string; text: string } {
  const subject = job.kind === "receipt" ? "Your order is confirmed" : "Your order was cancelled";
  return { to: job.email, subject, text: `${subject}. Thank you for shopping with us.` };
}
