import { _parseCommand as parse } from "./ipc.web";

it("free text and 'cami X' go to Cami; 'ask X' stays Karen's; commands unchanged", () => {
  expect(parse("open the calendar")).toEqual({ kind: "cami", body: "cami open the calendar" });
  expect(parse("Cami  ask Jarvis how the traders did")).toEqual({ kind: "cami", body: "cami ask Jarvis how the traders did" });
  expect(parse("ask what's ready")).toEqual({ kind: "ask", body: "ask what's ready" });
  expect(parse("approve all").kind).toBe("approve");
  expect(parse("answer q12 yes").kind).toBe("answer");
});
