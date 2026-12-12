# Skill: morning_briefing
Summary: Start-of-day briefing with weather, top news, laptop health, today's reminders, and open todos (use for "good morning", "brief me", "what's my day").

Instructions:
1. web_agent: get_weather for the user's city (from memory if known; if unknown, skip weather and suggest the user tell Appu their city), then news_search for 3 top headlines (technology + India if no preference saved).
2. system_agent: get_system_status for battery, CPU, RAM, and disk.
3. scheduler_agent: list_reminders and keep only those due today.
4. productivity_agent: list_todos (high priority first).
5. Final reply, spoken-friendly, in this order:
   - Greeting appropriate to the time of day, addressing the user by title
   - **Weather:** one line with temperature, condition, rain chance
   - **Headlines:** 3 bullets with source names
   - **Today:** reminders with times, then top 3 todos
   - **Systems:** one line on battery and anything needing attention
   - One short, useful suggestion for the day
