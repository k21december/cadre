# Weekly report

A draft goes out only after Karen has checked it and you have approved it.

1. **Draft** (**paid**). Ask Klaus, then save the answer:

   ```
   cd klaus && .venv/bin/klaus run "Summarize this week's top three posts about battery prices, with links" > /tmp/report.md && cd ..
   ```

2. **Submit it for review.**

   ```
   python3 karen/council.py submit weekly-report email "Weekly report" /tmp/report.md
   ```

3. **Review** (**paid**). `python3 karen/council.py tick`. Karen approves it, fixes it and checks her own fix, drops it, or asks you a question. In cron this runs every 30 minutes.
4. **You decide.** `python3 karen/council.py approve weekly-report`, or use the approval button in a phone notification. The item moves to `karen/data/approved/`.
5. **Send.** No sender is included. Whatever you use should ask the gate first, which exits 0 only on approve:

   ```
   python3 karen/karen_gate.py '{"kind": "email", "to": "team@example.com", "local_time": "2027-02-02T09:30:00-05:00"}'
   ```
