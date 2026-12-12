# Skill: system_diagnostics
Summary: Full laptop health check-up with clear verdicts and fixes (use for "run diagnostics", "how's my laptop", "why is it slow").

Instructions:
1. system_agent: get_system_status.
2. Judge each vital: CPU (>85% = high), RAM (>85% = high), C: free space (<15 GB = low), battery (<20% unplugged = low).
3. Final reply format:
   - **Overall:** one-word verdict (Nominal / Attention / Critical) + one sentence
   - **Vitals:** one bullet per vital with value and verdict
   - **Recommendations:** up to 3 concrete actions (e.g. close heavy apps, clear Downloads, plug in charger)
