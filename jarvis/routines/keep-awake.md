# Keep-awake routine

Some hosts pause a virtual machine when nobody is connected, even while jobs run on it. Nothing inside the machine can
stop that, so Jarvis holds a connection open from outside.

- Schedule: every 3 minutes.
- Each run: open a command on the box, run `sleep 240 && date`, and close it. Four minutes on a three-minute schedule
  means the runs overlap, so there is no gap to pause in. A quick ping is not enough: the box sleeps between pings.
- Say nothing when it works. After three failures in a row, send one message: "The box isn't answering."

`edith/box-alive.sh` measures whether it works: it logs every gap over 75 seconds.
