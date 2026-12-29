// revsurf: node=worker.src.queue:nextJob
import assert from "node:assert/strict";
import { test } from "node:test";
import { nextJob, type Job } from "../../worker/src/queue.ts";

const job = (id: number, runAt: number): Job => ({ id, kind: "receipt", email: "a@b.co", runAt });

test("takes the earliest job that is due", () => {
  const jobs = [job(1, 30), job(2, 10), job(3, 99)];
  assert.equal(nextJob(jobs, 50)?.id, 2);
  assert.equal(nextJob(jobs, 50)?.id, 1);
  assert.equal(nextJob(jobs, 50), null);
  assert.equal(jobs.length, 1);
});
