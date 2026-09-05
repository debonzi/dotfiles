---
description: Delete Pi sessions older than a number of days
argument-hint: "<days>"
---
Delete every `*.jsonl` Pi session file last modified more than $1 days ago under the directory specified by `PI_CODING_AGENT_SESSION_DIR`, or `~/.pi/agent/sessions` when it is unset. First validate that `$1` is a positive integer. Delete files directly without using a trash utility or asking for confirmation, but never delete the current `PI_SESSION_FILE`. Report the deleted paths and total count. Do not delete any other files.
