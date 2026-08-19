---
description: Process tasks in isolated Pi sessions and create one commit per completed task
argument-hint: "<task_id> [task_id...]"
---
Manage the implementation of tasks `$@` in separate, fresh Pi processes.

Execution rules:

1. Process the tasks sequentially, respecting their dependencies and the order provided.
2. For each task, start a fresh Pi session in the current repository, with a name similar to `db11-shipit-work-<task_id>`.
3. Do not restrict skill discovery. The fresh session must load all installed skills normally, including skills applicable to the current project.
4. Send the following as the fresh session's initial prompt:

   /skill:db11-shipit work <task_id>

   The requester separately and explicitly authorizes delegation to this fresh Pi process and authorizes exactly one local Git commit for task <task_id> if and only if the task is successfully implemented, verified, durably completed in Wyrd, and the commit contains only task-scoped changes. Follow the repository Conventional Commits convention. Do not push, deploy, or access remote servers. Do not include unrelated work or proceed to another task. If the task cannot be completed successfully, leave it open, do not commit, and report the blocker.

5. Wait for the fresh session to finish before continuing.
6. After each execution, verify locally that:
   - the task was completed in Wyrd;
   - all required checks passed;
   - exactly one task-specific commit was created;
   - the commit follows Conventional Commits;
   - no uncommitted changes related to the execution remain.
7. Start the next task only if the previous task completed successfully.
8. If a task fails, becomes blocked, or leaves an inconsistent state, stop the sequence. Do not create a corrective commit yourself and do not proceed to subsequent tasks.
9. Do not push, deploy, or access remote servers.
10. At the end, provide a per-task summary containing the result, commit identifier, and checks performed.
