# Answer support tickets

Klaus reads a queue and drafts replies. Each reply is stored only after you approve it.

1. Put some tickets in a file:

   ```
   echo '[{"id": "T1", "subject": "Refund", "customer": "sam@example.com", "body": "My order came broken."}]' > /tmp/tickets.json
   ```

2. Point Klaus at it and ask (**paid**):

   ```
   cd klaus
   KLAUS_TICKETS_FILE=/tmp/tickets.json .venv/bin/klaus run "Find the refund ticket and draft a kind reply"
   ```

3. Sending is a separate action with the `write` and `external` scopes, so the web console and the Discord bot stop and ask the owner before it runs. No answer means no.

`klaus/klaus/workers/tickets.py` is also the shortest worked example of a tool with a read, a draft and a gated action. To add your own, see [custom-tool.md](../klaus/docs/custom-tool.md).
