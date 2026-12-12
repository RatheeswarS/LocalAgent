# Skill: focus_session
Summary: Deep-work mode: start a timed focus session, optionally silence distractions, and log the goal (use for "focus mode", "help me concentrate", "pomodoro").

Instructions:
1. productivity_agent: start_focus_session with the requested minutes (default 25). Only set close_distractions=true if the user asked to block or close distractions.
2. productivity_agent: save_quick_note "Focus session: <goal>" if the user stated a goal.
3. media_agent: if the user asked for quiet, toggle_mute.
4. Final reply: one or two sentences confirming the length, end time, and goal. Encouraging but brief.
