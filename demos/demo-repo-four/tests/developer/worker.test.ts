// revsurf: node=worker.src.retry:sendWithRetry
// revsurf: node=worker.src.main:runDueJobs
import assert from "node:assert/strict";
import { test } from "node:test";
import { runDueJobs } from "../../worker/src/main.ts";
import { sendWithRetry } from "../../worker/src/retry.ts";

test("waits between attempts", async () => {
  const waits: number[] = [];
  const fail = async () => { throw new Error("down"); };
  await assert.rejects(sendWithRetry(fail, 4, 500, async (ms) => { waits.push(ms); }), /down/);
  assert.deepEqual(waits, [500, 500, 500]);
});

test("sends due emails", async () => {
  const jobs = [{ id: 1, kind: "receipt" as const, email: "a@b.co", runAt: 1 }];
  assert.equal(await runDueJobs(jobs, 5, async () => {}), 1);
});
