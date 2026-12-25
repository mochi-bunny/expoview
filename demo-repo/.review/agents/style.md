# Style notes: blind_summary

- Write one plain sentence, then short pseudocode that a reader can scan from top to bottom.
- If the code retries, the sentence must state the total number of attempts, the delay strategy (fixed vs exponential), and whether the final exception re-raises or is swallowed. If it does not retry, do not mention retries.
- Never speculate about intent; describe only observable code behavior.
