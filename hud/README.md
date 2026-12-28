# Cadre HUD

The HUD is the web dashboard for Cadre. It shows what the agents are doing, what is waiting on you, and lets you answer, approve and ask from a laptop or phone. It is a React and TypeScript app built with Vite. The build is static files, so any web host can serve it, and it can be added to a phone's home screen.

## Pages

| Page | What it shows |
|---|---|
| Now | Each agent and its current step, what waits on you, the task list, and box health |
| Home | Cami's face, the "needs you" and "ready" counts, a quick ask box, and the top question |
| Ask Cami | A chat with Cami, with approve and skip buttons on replies that need them |
| Approve | Items ready for approval, one by one or all at once |
| Builds | Project builds, with phases and cost |
| Activity | Today's plan, Cami's running tasks, and the activity log |
| Board | The task board the agents share, with a history for each task |
| Browser Automator | A live view of the box's browser, with take over and hand back |

Swipe, use the Left and Right keys, or tap the dots to change page. Cmd+K or Ctrl+K opens the command bar.

## How it talks to the rest of Cadre

**Cami's API.** The HUD posts the Cami password to `/api/login` and gets a token. It keeps the token in memory and sends it as `Authorization: Bearer` on every other call:

- `/api/now`, `/api/tasks`, `/api/board` and `/api/live` read the current state.
- `/api/act` sends Cami a request. `/api/approve/<id>` and `/api/tasks/<id>/stop` approve or stop a task.
- `/api/board/<id>/answer` answers an agent's question.
- `/api/browser/takeover` and `/api/browser/handback` switch who drives the browser.

**The status file.** The box publishes one encrypted JSON file. The HUD fetches it about every 25 seconds and decrypts it in the browser. It feeds the Approve, Builds and Activity pages, and it is the fallback for Now when the box is off. By default the HUD looks for `../data/council/status.json`, relative to its own address.

**ntfy.** Command bar text, approvals and answers to "Needs you" questions are posted to an ntfy topic. The topic name comes from inside the encrypted file. Replies arrive on `<topic>-reply`.

**The voice model.** `src/realtime.ts` connects to the OpenAI Realtime API over WebRTC, using your own OpenAI key. The HUD never handles that key. A desktop shell holds it and passes the page a short-lived secret through `window.__CAMI_NATIVE__`. That shell is not in this repo, so **in a plain browser the voice panel is hidden and the mic buttons do not capture speech**. The prompt, tools and voices are in `src/realtime.json`.

## Run it

You need Node 22 or newer.

```
npm ci
npm run mock        # invented data, no box and no password needed
npm test
npm run build       # type check, then static files in dist/
```

In mock mode the Now page stays on "Loading", because its data only comes from a box or a published status file.

To run the real client against a sample status file:

```
mkdir -p public/data/council
STATUS_PASSWORD=choose-one node tools/encrypt_status.mjs fixtures/status.sample.json public/data/council/status.json
npm run dev
```

Then unlock the page with the password you chose. `public/data/` is git-ignored. Delete it before a real build, or the sample is copied into `dist/`.

Enter the Cami address and password in Settings. You can also set the default address at build time:

```
VITE_CAMI_URL=https://your-box.your-tailnet.ts.net npm run build
```

The build's Content-Security-Policy only allows a box on localhost or `*.ts.net` (Tailscale). For any other host, edit the policy in `vite.config.ts`.

## Security notes

- **Status file:** encrypted with AES-256-GCM before it is published. The key comes from your password through PBKDF2-SHA256 with 600,000 iterations and a random salt (`tools/encrypt_status.mjs`). Anyone can download the file and guess offline, so use a long password.
- **Dashboard password:** decryption happens in the browser, and the web client never sends this password anywhere. "Remember on this device" saves it in `localStorage`.
- **Cami password:** a separate password. It is saved in `localStorage` and sent only to the Cami address you set.
- **ntfy:** messages are not encrypted by the HUD, and browser posts go through public ntfy servers (`BROWSER_PUBLISH_BASES` in `src/ipc.web.ts`). Anyone who knows the topic can read them. Keep the topic secret, or use your own server and add it to the policy.
- **Page content:** the policy blocks inline and third-party scripts. Status data and replies are rendered as text, never as raw HTML.

## What needs a running box

Now (live), Ask Cami, Board, Cami's tasks and the Browser Automator need the box to be on and reachable. Approvals and answers are only acted on when the box is listening. With the box off, you still see the last published status file, marked as stale.
