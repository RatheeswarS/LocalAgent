# Skill: web_research
Summary: Research a topic live on the web, synthesize key facts with source links, and optionally save a briefing to workspace.

Instructions:
1. Use web_agent to search the live web (or news_search for current events) and read 1 relevant source page if snippets lack detail.
2. Structure the briefing cleanly using these exact sections:
   - **Overview:** 2-3 crisp sentences answering the core question
   - **Key Takeaways:** 3-5 concrete bullet points
   - **Sources:** bulleted list of page titles and URLs actually returned by web_agent
3. If the user asks to save or export the research, delegate to file_agent to write a cleanly named `.md` file inside `workspace/`.