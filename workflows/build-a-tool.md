# Build a small tool

1. **Ask.** Tell Jarvis "build a unit converter command line tool with tests", or start it yourself (**paid**):

   ```
   python3 edith/pipeline.py create unit-converter "A Python CLI that converts Celsius to Fahrenheit, with tests"
   ```

2. **Plan.** Claude Code writes `PLAN.md` and splits the build into phases. Each phase has a check command.
3. **Build.** Each phase runs in the background under the project's dollar cap. A phase counts as done only when its check passes, whatever the engine says.
4. **Recover.** Network errors, usage limits and a dead worker are retried without you. A phase whose check keeps failing pauses the build.
5. **Review.** Karen reads a paused build. She sends the builder a specific fix, or asks you if it needs a login, a payment or a decision.
6. **Push.** Pushing is off by default. Before you push, scan for secrets and pass the count to the gate:

   ```
   python3 karen/karen_gate.py '{"kind": "push", "leaks": 0}'
   ```

Follow along with `python3 edith/pipeline.py projects`, or on the HUD's Builds page.
