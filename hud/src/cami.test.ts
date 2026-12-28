import { isOpenAction, parseCamiReply } from "./cami";

describe("parseCamiReply", () => {
  it("reads a Cami JSON reply", () => {
    const r = parseCamiReply(JSON.stringify({ cami: 1, say: "Opening Canvas.", show: "", action: { open: "https://canvas.example.edu" }, task_id: "t1", needs_approval: false }));
    expect(r).toEqual({ say: "Opening Canvas.", show: "", action: { open: "https://canvas.example.edu" }, task_id: "t1", needs_approval: false });
    expect(isOpenAction(r!.action)).toBe(true);
  });

  it("fills defaults for missing or wrong-typed fields", () => {
    expect(parseCamiReply('{"cami":1,"say":"On it."}')).toEqual({ say: "On it.", show: "", action: null, task_id: null, needs_approval: false });
    expect(parseCamiReply('{"cami":1,"say":5,"action":[1],"needs_approval":"yes"}')).toEqual({ say: "", show: "", action: null, task_id: null, needs_approval: false });
  });

  it("leaves council plain text and other JSON alone", () => {
    for (const t of ["Rover v2 is in phase 3.", "", "{not json", "[1]", "null", "42", '{"say":"x"}', '{"cami":2,"say":"x"}', '{"cami":"1","say":"x"}']) {
      expect(parseCamiReply(t)).toBeNull();
    }
  });

  it("only open/open_app are HUD actions", () => {
    expect(isOpenAction({ open_app: "Terminal" })).toBe(true);
    expect(isOpenAction({ grok: "how are the bots" })).toBe(false);
    expect(isOpenAction(null)).toBe(false);
  });
});
