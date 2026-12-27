# Seeded Problems in `demo-repo-three/`

A small library-lending app for trying out the tool by hand.
To test it fairly, run the tool first and note what you find, then check it against this list.

All developer tests pass, including those that assert the planted bugs.

## Planted problems

| # | Where | Problem | Expected result |
|---|---|---|---|
| 1 | `lending.loans:next_reader` | Picks the newest person in the queue. The design says the one who has waited longest. | `diverges` and `acceptance_failing` |
| 2 | `lending.loans:due_date` | Due after 14 days. The design says 21. | `diverges` |
| 3 | `lending.fees:late_fee` | No maximum. The design caps it at 10. | `diverges` |
| 4 | `members.accounts:Member.can_borrow` | Allows a sixth book. The design stops at 5. | `diverges` |
| 5 | `notices.reminders:send_reminder` | Fixed delay, and returns `False` on failure. The design says exponential backoff and re-raise. | `diverges` |
| 6 | `members.accounts` ↔ `lending.loans` | Dependency cycle | 2 cycle links |
| 7 | `lending.fees` → `notices.messages` | Forbidden import | `layer_violation` (`S-LAYER-01`) |
| 8 | `members.names:tidy_name` ≈ `notices.messages:tidy_title` | Near-duplicate functions | Duplicate link |
| 9 | `lending.loans:lend` | Correct, but only has a developer test | `developer_tests_only` |

Only number 1 has a failing acceptance test. Numbers 2 to 5 can be found only by comparing the
summary with the design.

## Correct code

These match their designs, so they must not be reported as `diverges`: `renew`, `needs_reminder`.

## Things to try

1. **Fix a bug.** In `next_reader`, change `waiting.pop()` to `waiting.pop(0)` and analyse again.
   Its acceptance test should pass. The old developer test will now fail, because it asserts the bug.
2. **Change a design.** Edit `.review/ought/notices.md`, then analyse again and refresh the viewer.
   The new design text should appear, and the summaries should be reused.
3. **Review something.** Run `revsurf serve`, then accept, contest and comment on a few cards.
4. **Change accepted code.** Accept `renew`, edit it, and analyse again. It should need review again.
