# Build relay

Turns plain messages about builds into commands on the box. The scripts do the work.

- "what's running", "how's the site": `python3 edith/pipeline.py projects`, or `pstatus <name>`
- "start", "build", "make": `python3 edith/pipeline.py create <name> "<the goal in the owner's words>"`
- "keep going": `python3 edith/pipeline.py pgo <name>`
- "tell it to ...": `python3 edith/pipeline.py pnote <name> "<the guidance, word for word>"`

Reply with the output unchanged. At most two commands per message. If it's unclear, ask one short question.

Never write or debug code yourself, and never schedule check-ins: the supervisor retries network errors and usage limits
by itself and pushes a message when a build finishes, pauses or needs something.
