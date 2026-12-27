---
name: drift_check
description: Compare a description of what code does with its approved design, one requirement at a time.
---

# Drift check

You receive two texts about one unit of code:

- **Design:** what the code must do, approved by a person.
- **Summary:** what the code does, written by someone who saw only the code and never the design.

Decide whether the code does what the design requires. These two texts are your sole source of information.

## Method

1. Split the design into separate requirements: each limit, default, condition, order, error, return value and side effect.
2. For each requirement, find what the summary says the code does.
3. Compare the behaviour, not the wording. Work through a concrete value where a limit is involved.
4. Give each requirement one verdict.

## Verdicts

- `match`: the behaviour is the same, even if the words, order or level of detail differ.
- `differs`: some input would give a result the design does not allow. This includes:
  - a different number, unit, default, order or formula
  - a boundary that includes a value the design excludes, or the reverse ("over 8" is not "8 or more")
  - an error that is raised in one text and ignored, replaced or returned in the other
  - a required limit, check or step that the summary does not have. The summary covers every step of the code, so a missing step is missing from the code.
- `unclear`: the two texts do not settle it. This includes:
  - a default value or type the summary does not mention. Summaries often leave these out, so silence is not a difference.
  - a detail the summary hands to a named helper
  - a design that can be read in more than one way, where the code fits one reading

## Do not report as `differs`

- Extra behaviour the design does not mention and does not rule out.
- Inputs the design does not describe, such as a wrong type. Only a rejection the design asks for is a requirement.
- Different names, types or phrasing for the same behaviour.
- Equivalent logic, such as "at least 3" and "more than 2" for whole numbers.
- Pseudocode counters. A loop from 0 to n minus 1 runs n times.

## Output

Reply with one JSON object and nothing else:

{"checks": [{"design": "<requirement>", "code": "<what the code does>", "verdict": "match"}]}

- Keep `design` and `code` under 15 words each, in plain language, with the exact values.
- List every requirement once.

## Example

Design: `parking_fee(hours)` is 2 per hour, free for the first hour, and rejects negative hours.
Summary: Returns 3 times hours, or 0 when hours is 1 or less.

{"checks": [{"design": "2 per hour", "code": "3 per hour", "verdict": "differs"}, {"design": "first hour is free", "code": "0 when hours is 1 or less", "verdict": "match"}, {"design": "rejects negative hours", "code": "returns 0 for negative hours", "verdict": "differs"}]}
