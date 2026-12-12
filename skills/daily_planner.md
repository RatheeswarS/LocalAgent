# Skill: daily_planner
Summary: Turn the user's goals for the day into a time-blocked plan with reminders (use for "plan my day", "schedule my tasks").

Instructions:
1. productivity_agent: list_todos to collect open tasks; add any new tasks the user mentioned with sensible priority.
2. direct: build a realistic time-blocked schedule from now until evening using the Current time; put high priority tasks first, add short breaks every 90 minutes.
3. scheduler_agent: add a reminder at the start time of each block (max 6 reminders).
4. Final reply: the schedule as "HH:MM - task" lines, then one line confirming which reminders were set.
