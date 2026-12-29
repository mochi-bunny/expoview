export type Job = { id: number; kind: "receipt" | "cancelled"; email: string; runAt: number };

/** Remove and return the next job that is due. */
export function nextJob(jobs: Job[], now: number): Job | null {
  const due = jobs.filter((job) => job.runAt <= now);
  if (due.length === 0) return null;
  const first = due.reduce((a, b) => (b.runAt < a.runAt ? b : a));
  jobs.splice(jobs.indexOf(first), 1);
  return first;
}
