# Triage messages

Jarvis sends routine sorting to [DumE](../dume/README.md), which uses a free or cheap model.

1. **Ask.** From the repository root, include the text you want sorted:

   ```
   klaus/.venv/bin/python jarvis/bus.py add dume "Label each message urgent, routine or ignore. 1) The production server is down. 2) Weekly newsletter: 20% off."
   klaus/.venv/bin/python jarvis/bus.py run
   klaus/.venv/bin/python jarvis/bus.py list
   ```

2. **Review.** You read the result. If DumE has no endpoint configured, the task shows `offline` and uses a simple keyword label.
3. **Follow up.** If something needs more work, ask Jarvis to send it to Klaus or Edith. DumE only returns text and takes no actions.
