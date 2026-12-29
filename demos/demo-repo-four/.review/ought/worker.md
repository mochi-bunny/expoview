Design-Version: v1
Ratified-By: demo

# Ratified Design: worker

<!-- node: worker.src.queue:nextJob -->
## nextJob
`nextJob(jobs, now)` removes and returns the job with the earliest run time, out of those that are due. When nothing is due it returns null and leaves the list alone.

<!-- node: worker.src.retry:sendWithRetry -->
## sendWithRetry
`sendWithRetry(send, attempts, delayMs)` makes up to 4 attempts in total. The wait starts at 500 ms and doubles after each failure. If every attempt fails, the last error is thrown.
