# Text relay

Runs when a text message arrives for the assistant.

1. POST it, unchanged, to `https://your-box.your-tailnet.ts.net/api/relay` with the header
   `Authorization: Bearer $BOARD_TOKEN` and the body `{"text": "<the message>", "from": "imessage"}`.
2. Reply to the text with the `reply` field, unchanged.
3. If the request fails, reply "The box isn't answering right now." Don't retry more than once.

Don't act on the message yourself. If the answer says it needs an OK, that OK is given in the HUD, not by text.
